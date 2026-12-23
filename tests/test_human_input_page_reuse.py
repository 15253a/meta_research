"""Exercise exact human input reads with real Owners and isolated stored facts."""
import json

import pytest
from sqlalchemy import text

from meta_research import context_presentation as presentation
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.research_content import read_content
from test_research_content_reader import channel
from test_root_workspace import _make
from test_public_plan_stage import _confirm_direct_quest
from test_dataset_effect_scope_recovery import _scope


@pytest.fixture
def source(tmp_path):
    runtime = _make(tmp_path / "runtime")
    try:
        created = _confirm_direct_quest(runtime)
        quest = runtime.owners.research_graph.query_question(created["initialization_id"])
        record = runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest.quest_ref, original_text="研究材料。" * 3000,
            idempotency_key="guidance")
        yield runtime, quest, record, canonical_hash(record["guidance"])
    finally:
        runtime.close()


def read(source, cache, **kwargs):
    runtime, quest, record, version_ref = source
    return read_content(runtime.owners.research_graph, runtime.owners.research_memory,
        quest_ref=quest.quest_ref, source_ref=record["constraint_ref"],
        version_ref=version_ref, page_cache=cache,
        human_collaboration=runtime.owners.human_collaboration, **kwargs)


def test_human_input_pages_reuse_encoding_and_one_verified_owner_read(source, monkeypatch):
    runtime, quest, _, _ = source
    opened = runtime.owners.agent_runtime.open_human_request(
        request_kind="offline_action",
        obligation="Provide extended material note for exact page cache check",
        business_purpose="Verify cached pagination on HumanRequest responses.",
        target_assertion={"quest_ref": quest.quest_ref},
        acceptance_conditions=("Provide long note.",),
        direct_waiter={
            "waiter_ref": "page-reuse-waiter",
            "generation": 1,
            "target_assertion": {"quest_ref": quest.quest_ref},
            "wait_scope": "local",
            "other_blockers": [],
        },
        quest_ref=quest.quest_ref,
        idempotency_key="page-reuse-req",
    )
    runtime.owners.human_collaboration.respond_to_human_request(
        opened["request_ref"],
        decision="provided",
        facts={"observation": "研究材料。" * 1500},
        note="Extended cached response.",
        idempotency_key="page-reuse-resp",
    )
    help_page = runtime.owners.human_collaboration.query_research_help_page(quest_ref=quest.quest_ref)
    latest = help_page["items"][0]["responses"][-1]
    resp_ref = latest["response_ref"]
    resp_version = canonical_hash(latest)

    encodings, verifications = [], []
    encode = presentation._json
    verify = runtime.owners.human_collaboration.query_research_help_response
    def counted_encode(value):
        raw = encode(value)
        encodings.append(len(raw.encode("utf-8")))
        return raw
    def counted_verify(request_ref, response_ref, *, quest_ref):
        verifications.append(response_ref)
        return verify(request_ref, response_ref, quest_ref=quest_ref)
    monkeypatch.setattr(presentation, "_json", counted_encode)
    monkeypatch.setattr(runtime.owners.human_collaboration, "query_research_help_response", counted_verify)
    cache = presentation.ExactContextPages()
    pages, offset, chunks = [], 0, []
    while True:
        page = read_content(
            runtime.owners.research_graph,
            runtime.owners.research_memory,
            quest_ref=quest.quest_ref,
            source_ref=resp_ref,
            version_ref=resp_version,
            page_cache=cache,
            human_collaboration=runtime.owners.human_collaboration,
            offset=offset,
            limit=8192,
        )
        pages.append(page)
        chunks.append(page["text"])
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]
    assert len(pages) >= 2
    assert "研究材料" in "".join(chunks)
    assert all("content_hash" not in page for page in pages)
    assert len({page["total_bytes"] for page in pages}) == 1
    assert len(encodings) == 1
    assert len(verifications) == 2 * len(pages)


def test_warm_human_pages_reject_corrupt_original_and_recover(source):
    runtime, _, record, _ = source
    cache = presentation.ExactContextPages()
    original = read(source, cache)
    with runtime._database.fenced_write() as c:
        payload = c.execute(text("SELECT guidance_json FROM hc_soft_constraints WHERE constraint_ref=:ref"),
                            {"ref": record["constraint_ref"]}).scalar_one()
        corrupt = json.loads(payload)
        corrupt["text"] = "Changed original"
        c.execute(text("UPDATE hc_soft_constraints SET guidance_json=:payload WHERE constraint_ref=:ref"),
                  {"ref": record["constraint_ref"], "payload": canonical_json(corrupt)})
    with pytest.raises(OwnerConflict, match="guidance_binding_invalid"):
        read(source, cache)
    with runtime._database.fenced_write() as c:
        c.execute(text("UPDATE hc_soft_constraints SET guidance_json=:payload WHERE constraint_ref=:ref"),
                  {"ref": record["constraint_ref"], "payload": payload})
    assert read(source, cache) == original
    assert read(source, presentation.ExactContextPages()) == original


def test_material_arrival_changes_full_representation_and_scope_stays_live(source):
    runtime, quest, record, version_ref = source
    cache = presentation.ExactContextPages()
    original = read(source, cache)
    receiver = {"kind": "quest", "quest_ref": quest.quest_ref}
    command = {"receiver": receiver, "description": "Newly available material", "selections": []}
    with runtime._database.fenced_write() as c:
        c.execute(text("INSERT INTO hc_work_material_submissions "
            "(submission_ref,idempotency_key,command_hash,command_json,receiver_json,anchor_kind,anchor_ref,state,created_at) "
            "VALUES ('material-page','material-page',:hash,:command,:receiver,'guidance',:ref,'ready',1)"),
            {"hash": canonical_hash(command), "command": canonical_json(command),
             "receiver": canonical_json(receiver), "ref": record["constraint_ref"]})
    changed = read(source, cache)
    assert changed["total_bytes"] > original["total_bytes"]
    assert "content_hash" not in changed
    assert changed == read(source, None)
    assert "version_ref" not in changed
    call = channel(runtime, quest)
    args = {"source_ref": record["constraint_ref"]}
    assert not call(**args).get("isError")
    assert call(**{**args, "version_ref": "wrong"}).get("isError")
    _scope(runtime, quest_ref=quest.quest_ref, run_ref=quest.quest_ref,
           root_ref=quest.question_ref, generation=2)
    assert call(**args).get("isError")
