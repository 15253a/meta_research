from fastapi.testclient import TestClient
from test_research_datasets import _runtime, _quest, _asset
from meta_research.web import create_app


def test_authenticated_user_can_explicitly_add_guidance_and_choose_output_language(tmp_path):
 r = _runtime(tmp_path / "r")
 try:
  q = _quest(r, "one"); other = _quest(r, "other")
  client = TestClient(create_app(r, base_url="http://testserver", control_key="isolated-test"))
  auth = client.post("/auth/bootstrap", headers={"Origin": "http://testserver"}, json={"token": r.authentication.issue_bootstrap_token()})
  assert auth.status_code == 200
  headers = {"Origin": "http://testserver", "X-CSRF-Token": auth.json()["csrf_token"], "Idempotency-Key": "guidance-one"}
  assert client.get("/api/v1/preferences").json()["output_language"] == "zh"
  assert client.put("/api/v1/preferences", headers=headers, json={"output_language": "en"}).status_code == 200
  assert client.get("/api/v1/preferences").json()["output_language"] == "en"
  payload = {
   "scope_ref": f"quest:{q.quest_ref}",
   "text": "Isolated test user: compare the two observations; this is advice, not authorization.",
   "strength": 3,
   "semantic_scope": {"kind": "question", "quest_ref": q.quest_ref, "question_ref": q.question_ref},
  }
  assert client.post("/api/v1/human-collaboration/guidance", headers={"Origin": "http://testserver"}, json=payload).status_code == 403
  assert client.post("/api/v1/research-inputs", headers=headers, json={"quest_ref": q.quest_ref, "text": "removed"}).status_code in {404, 405}
  revision = r.owners.human_collaboration.query_snapshot().revision
  response = client.post("/api/v1/human-collaboration/guidance", headers=headers, json=payload)
  assert response.status_code == 201, response.text
  assert r.owners.human_collaboration.query_snapshot().revision == revision + 1
  value = response.json()
  assert client.post("/api/v1/human-collaboration/guidance", headers=headers, json=payload).json() == value
  assert r.owners.human_collaboration.query_snapshot().revision == revision + 1
  page = client.get("/api/v1/research-library/human", params={"quest_ref": q.quest_ref}).json()
  assert len(page["items"]) == 1
  assert "work_materials" in page
  reader = page["items"][0]["reader"]
  body = client.get("/api/v1/research-content", params={"quest_ref": q.quest_ref, **reader["arguments"]})
  assert body.status_code == 200, body.text
  assert "Isolated test user" in body.json()["text"]
  assert client.get("/api/v1/research-content", params={"quest_ref": other.quest_ref, **reader["arguments"]}).status_code == 409
  questions = client.get("/api/v1/research-library/questions", params={"quest_ref": q.quest_ref}).json()
  assert questions["items"][0]["question_ref"] == q.question_ref
  assert questions["items"][0]["history_reader"]["arguments"]["question_ref"] == q.question_ref
  assert questions["items"][0]["history_reader"]["operation_id"] == "research_graph.question_history.read"
  assert questions["items"][0]["reader"]["arguments"]["source_ref"] == q.question_ref
  history = client.get("/api/v1/research-library/questions", params={"quest_ref": q.quest_ref, "question_ref": q.question_ref})
  assert history.status_code == 200 and history.json()["items"] == []
  assert client.get("/api/v1/research-library/questions", params={"quest_ref": q.quest_ref, "question_ref": other.question_ref}).status_code == 409
  assert client.get("/api/v1/research-library/questions", params={"quest_ref": q.quest_ref, "question_ref": "missing"}).status_code == 409
 finally: r.close()


def test_human_request_reply_and_generic_evidence_keep_exact_receipts(tmp_path):
 r = _runtime(tmp_path / "r")
 try:
  q = _quest(r, "one"); asset = _asset(r)
  r.owners.research_graph.accept_asset_role(binding=asset, role="evidence", quest_ref=q.quest_ref, idempotency_key="origin")
  leaf = r.owners.research_graph.resolve_reasoning_historical_evidence_leaf(quest_ref=q.quest_ref, ref=asset.version_ref)
  assert leaf["kind"] == "AssetVersion" and leaf["source_subject_ref"] == asset.asset_ref
  guide = r.owners.human_collaboration.submit_human_guidance(quest_ref=q.quest_ref, original_text="Explicit guidance notes", idempotency_key="guide")
  assert guide["constraint_ref"].startswith("soft_constraint_")
 finally: r.close()


def test_guidance_scope_pagination_and_corrupt_receipt_are_rejected(tmp_path):
 import pytest
 from sqlalchemy import text
 from meta_research.owners.common import OwnerConflict, canonical_hash
 from meta_research.research_content import read_content
 r = _runtime(tmp_path / "human-boundary")
 try:
  q = _quest(r, "one"); foreign = _quest(r, "foreign")
  hc = r.owners.human_collaboration
  with pytest.raises(OwnerConflict, match="guidance_scope_invalid"):
   hc.submit_human_guidance(quest_ref=q.quest_ref, original_text="wrong scope", semantic_scope={"kind": "question", "quest_ref": foreign.quest_ref, "question_ref": foreign.question_ref}, idempotency_key="foreign")
  values = [hc.submit_human_guidance(quest_ref=q.quest_ref, original_text=f"Test analyst observation {i}", idempotency_key=f"guide-{i}") for i in range(3)]
  first = hc.query_research_guidance(quest_ref=q.quest_ref, query="analyst", limit=2)
  second = hc.query_research_guidance(quest_ref=q.quest_ref, query="analyst", limit=2, offset=first["next_offset"], query_revision=first["query_revision"])
  assert len(first["items"]) == 2 and len(second["items"]) == 1 and second["next_offset"] is None
  assert {x["constraint_ref"] for x in first["items"] + second["items"]} == {v["constraint_ref"] for v in values}
  original = values[0]
  with pytest.raises(OwnerConflict, match="idempotency_conflict"):
   hc.submit_human_guidance(quest_ref=q.quest_ref, original_text="different", idempotency_key="guide-0")
  with pytest.raises(OwnerConflict, match="content_version_unbound"):
   read_content(r.owners.research_graph, r.owners.research_memory, quest_ref=q.quest_ref, source_ref=original["constraint_ref"], version_ref="0" * 64, human_collaboration=hc)
  version_ref = canonical_hash(original["guidance"])
  with r._database.write() as c:
   c.execute(text("UPDATE hc_soft_constraints SET guidance_json='broken' WHERE constraint_ref=:ref"), {"ref": original["constraint_ref"]})
  with pytest.raises(OwnerConflict, match="guidance_binding_invalid"):
   hc.read_research_guidance(original["constraint_ref"], quest_ref=q.quest_ref, version_ref=version_ref)
 finally: r.close()
