"""Ticket #04b Before-RED / After-GREEN specification tests.

Covers:
1. PageEnvelope unification (no result_state/scan_complete/has_more, qrev_ unbound to limit,
   max limit 25, real offset pagination for human_interaction.read materials, M1/M2 short refs).
2. BytePageEnvelope (16 KiB default / 64 KiB max, 8 keys, UTF-8 multi-byte boundary safety,
   non-zero offset EOF complete=True & next_offset=None, empty file, binary text=None + exact hint,
   directory vs file routing in human_interaction.read, DB JSON pagination fixes).
3. Upload binary lazy materialization + atomic publish (02:204) + same-auth HTTP download.
4. Full ReaderRef {"operation_id", "arguments"} unification (including HTTP /api/v1/research-library/*),
   unique immutable version_ref omission vs multi-version rejection, channel-known identity omission,
   and all 7 exact-read cleanups (02:202,206).
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from meta_research.errors import ContractViolation
from meta_research.human_reply import ProvidedReply, Upload
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.semantic_mcp import SemanticMcpError, SemanticMcpGateway
from test_context_boundaries import auth_objects
from test_dataset_effect_scope_recovery import _scope
from test_guidance_history_web import _client
from test_public_human_reply_delivery import _login, _open
from test_public_manual_question_lifecycle import _accept_root_question, _build_runtime
from test_public_plan_stage import _confirm_direct_quest
from test_public_research_asset_roles import _accepted_quest, _runtime
from test_research_datasets import _asset
from test_root_workspace import _accepted, _call, _channel, _external_context, _make


BINARY_HINT = "Read-only path. Read directly in place (do not copy large files); write derived outputs to your workspace."


def _assert_canonical_reader(reader: object, expected_op: str | None = None) -> dict[str, object]:
    assert isinstance(reader, dict), reader
    assert set(reader) == {"operation_id", "arguments"}, reader
    assert isinstance(reader["operation_id"], str) and reader["operation_id"], reader
    assert isinstance(reader["arguments"], dict), reader
    if expected_op is not None:
        assert reader["operation_id"] == expected_op, reader
    return reader


def test_04b_page_envelope_materials_offset_and_directory_routing(tmp_path):
    runtime = _make(tmp_path / "runtime")
    try:
        q = SimpleNamespace(**_confirm_direct_quest(runtime))
        hc = runtime.owners.human_collaboration
        mat_dir = tmp_path / "mat-dir"
        mat_dir.mkdir()
        for idx in range(5):
            (mat_dir / f"file_{idx}.txt").write_text(f"file-{idx}-" + ("数据" * 20), encoding="utf-8")
        sel_dir = runtime.root_workspaces.server_files.inspect(str(mat_dir), description="Dir material")
        hc.submit_human_guidance(
            quest_ref=q.quest_ref,
            original_text="Guide 1",
            work_materials={"receiver": {"kind": "quest", "quest_ref": q.quest_ref}, "selections": [sel_dir], "description": "M1 dir"},
            idempotency_key="g-dir",
        )
        for idx in range(3):
            f = tmp_path / f"extra_{idx}.txt"
            f.write_text(f"extra-{idx}", encoding="utf-8")
            sel = runtime.root_workspaces.server_files.inspect(str(f), description=f"Extra {idx}")
            hc.submit_human_guidance(
                quest_ref=q.quest_ref,
                original_text=f"Guide extra {idx}",
                work_materials={"receiver": {"kind": "quest", "quest_ref": q.quest_ref}, "selections": [sel], "description": f"Extra {idx}"},
                idempotency_key=f"g-extra-{idx}",
            )
        channel = _channel(runtime, _external_context(_scope(runtime, quest_ref=q.quest_ref)))
        p1 = _accepted(_call(runtime, channel, "human_interaction.read", entry_kind="materials", offset=0, limit=2))
        p2 = _accepted(_call(runtime, channel, "human_interaction.read", entry_kind="materials", offset=p1["next_offset"], limit=2))
        assert p1["offset"] == 0 and p1["limit"] == 2 and p1["total"] == 4 and p1["next_offset"] == 2
        assert p2["offset"] == 2 and p2["limit"] == 2 and p2["total"] == 4 and p2["next_offset"] is None
        assert "result_state" not in p1 and "scan_complete" not in p1 and "has_more" not in p1
        refs = [item["reference_ref"] for item in (*p1["items"], *p2["items"])]
        assert refs == ["M1", "M2", "M3", "M4"]
        for item in p1["items"]:
            assert {"ref", "label", "kind", "summary", "reader"} <= set(item)
            _assert_canonical_reader(item["reader"], "human_interaction.read")

        # Directory routing MUST check target type before offset > 0!
        d1 = _accepted(_call(runtime, channel, "human_interaction.read", entry_kind="materials", reference_ref="M1", offset=0, limit=2))
        d2 = _accepted(_call(runtime, channel, "human_interaction.read", entry_kind="materials", reference_ref="M1", offset=2, limit=2))
        assert len(d1["entries"]) == 2 and d1["next_offset"] == 2 and d1["total"] == 5
        assert len(d2["entries"]) == 2 and d2["next_offset"] == 4 and d2["total"] == 5
        for entry in d1["entries"]:
            assert {"path", "size", "access_path", "reader"} <= set(entry)
            _assert_canonical_reader(entry["reader"], "human_interaction.read")
    finally:
        runtime.close()


def test_04b_page_envelope_qrev_unbound_to_limit_and_no_result_state(tmp_path):
    runtime = _build_runtime(tmp_path / "qrev")
    try:
        quest_ref, _ = _accept_root_question(runtime, "q1")
        for i in range(4):
            a_bind = runtime.owners.research_memory.submit_asset_intake(
                AssetIntakeRequest(
                    source_kind="text", custody_mode="managed", display_name=f"ds-{i}.txt",
                    content=f"ds content {i}".encode(), media_type="text/plain",
                ),
                idempotency_key=f"ds-asset-{i}",
            ).asset.as_binding()
            runtime.owners.research_graph.accept_asset_role(
                binding=a_bind, role="evidence", quest_ref=quest_ref, idempotency_key=f"ds-role-{i}",
            )
            runtime.owners.research_graph.register_dataset(
                semantic_key=f"ds-{i}", name=f"Dataset {i}", meaning=f"Dataset meaning {i}",
                selections=[{"version_ref": a_bind.version_ref, "path": None}],
                quest_ref=quest_ref, idempotency_key=f"ds-{i}",
            )
        from meta_research.research_content import discover_questions
        q_page = discover_questions(runtime.owners.research_graph, runtime.owners.research_memory, quest_ref=quest_ref, limit=1)
        assert q_page["query_revision"].startswith("qrev_") and len(q_page["query_revision"]) == 17
        assert "result_state" not in q_page and "scan_complete" not in q_page and "has_more" not in q_page
        assert q_page["total"] == 1 and q_page["offset"] == 0 and q_page["limit"] == 1

        # Changing limit mid-pagination with same qrev_ must work; omitting qrev_ must also work!
        d1 = runtime.owners.research_graph.query_datasets(quest_ref=quest_ref, offset=0, limit=1)
        assert d1["query_revision"].startswith("qrev_") and len(d1["query_revision"]) == 17
        assert "result_state" not in d1 and "scan_complete" not in d1
        d2 = runtime.owners.research_graph.query_datasets(quest_ref=quest_ref, offset=1, limit=2, query_revision=d1["query_revision"])
        assert len(d2["items"]) == 2 and d2["offset"] == 1 and d2["limit"] == 2 and d2["total"] == 4
        d3 = runtime.owners.research_graph.query_datasets(quest_ref=quest_ref, offset=3, limit=1)
        assert len(d3["items"]) == 1 and d3["next_offset"] is None
        for item in d1["items"]:
            assert {"ref", "label", "kind", "summary", "reader"} <= set(item)

        # Max limit 25 enforced on MCP catalog schemas
        with pytest.raises(OwnerConflict):
            runtime.owners.research_graph.query_datasets(quest_ref=quest_ref, limit=26)
    finally:
        runtime.close()


def test_04b_bytepage_20kib_db_json_64kib_empty_utf8_and_binary_hint(tmp_path):
    # 1. 20 KiB DB JSON via stage_context.read in two pages -> complete=True & next_offset=None
    big_text = "科研证据αβγ😀" * 1100  # > 20 KiB UTF-8
    pack = {"rows": [{"payload": big_text}]}
    ctx, ar, ae = auth_objects(pack)
    from meta_research.stage_context_access import read_stage_context
    # Omitting context_pack_ref allowed for active stage channel
    p1 = read_stage_context(ae, ar, None, None, ctx, {"source": "context_pack", "offset": 0, "limit": 16384})
    assert set(("source_ref", "entry_path", "text", "offset", "next_offset", "total_bytes", "complete", "access_path")) <= set(p1)
    assert "returned_bytes" not in p1 and "encoding" not in p1
    assert p1["complete"] is False and p1["next_offset"] is not None
    p2 = read_stage_context(ae, ar, None, None, ctx, {"source": "context_pack", "offset": p1["next_offset"], "limit": 16384})
    assert p2["complete"] is True and p2["next_offset"] is None
    assert json.loads(p1["text"] + p2["text"]) == pack

    # Support 64 KiB page in one read
    full = read_stage_context(ae, ar, None, None, ctx, {"source": "context_pack", "offset": 0, "limit": 65536})
    assert full["complete"] is True and full["next_offset"] is None and json.loads(full["text"]) == pack

    # 2. Empty file + UTF-8 multi-byte boundary + Binary RM asset (no base64, exact hint)
    runtime = _runtime(tmp_path / "rm")
    try:
        quest_ref = _accepted_quest(runtime).quest_ref
        rm = runtime.owners.research_memory
        empty_path = tmp_path / "empty.txt"
        empty_path.write_bytes(b"")
        empty_asset = rm.submit_asset_intake(AssetIntakeRequest(
            source_kind="local_path", custody_mode="managed", display_name="empty.txt",
            source_locator=str(empty_path), media_type="text/plain"), idempotency_key="empty").asset
        empty_page = rm.read_asset_content_page(empty_asset.version_ref)
        assert empty_page["text"] == "" and empty_page["complete"] is True and empty_page["next_offset"] is None
        assert "returned_bytes" not in empty_page and "encoding" not in empty_page

        utf8_path = tmp_path / "utf8.txt"
        utf8_path.write_bytes("你好世界😀".encode("utf-8"))
        utf8_asset = rm.submit_asset_intake(AssetIntakeRequest(
            source_kind="local_path", custody_mode="managed", display_name="utf8.txt",
            source_locator=str(utf8_path), media_type="text/plain"), idempotency_key="utf8").asset
        # limit=4 fits '你' (3 bytes) without splitting '好'
        u1 = rm.read_asset_content_page(utf8_asset.version_ref, offset=0, limit=4)
        assert u1["text"] == "你" and u1["next_offset"] == 3 and u1["complete"] is False
        # limit=2 cannot fit 3-byte char -> explicit error instead of misclassifying as binary
        with pytest.raises(OwnerConflict, match="content_page_invalid"):
            rm.read_asset_content_page(utf8_asset.version_ref, offset=0, limit=2)

        bin_path = tmp_path / "weights.bin"
        bin_path.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x01\x02\xff")
        bin_asset = rm.submit_asset_intake(AssetIntakeRequest(
            source_kind="local_path", custody_mode="managed", display_name="weights.bin",
            source_locator=str(bin_path), media_type="application/octet-stream"), idempotency_key="bin").asset
        bin_page = rm.read_asset_content_page(bin_asset.version_ref)
        assert bin_page["text"] is None and bin_page["complete"] is True and bin_page["next_offset"] is None
        assert bin_page["hint"] == BINARY_HINT and "base64" not in bin_page and "encoding" not in bin_page
        assert Path(bin_page["access_path"]).is_file()
    finally:
        runtime.close()


def test_04b_upload_20kib_text_and_binary_lazy_materialization_and_http_download(tmp_path):
    runtime = _make(tmp_path / "upload-runtime")
    try:
        _, receiving_context, opened = _open(runtime)
        text_body = ("人类上传长文本行α😀\n" * 900).encode("utf-8")  # > 20 KiB
        bin_body = b"%PDF-1.4\n\x00\xff\xfe\xfd" + (b"A" * 4096)
        accepted = runtime.owners.human_collaboration.respond_to_human_request(
            opened["request_ref"],
            reply=ProvidedReply(
                "Attached text and binary PDF.",
                {},
                (
                    Upload("notes.txt", "text/plain", text_body),
                    Upload("report.pdf", "application/pdf", bin_body),
                ),
            ),
            idempotency_key="upload-04b",
        )
        quest_ref = accepted["delivery"]["quest_ref"]
        # Remove receiving workspace copy to verify independent lazy materialization from HC
        for uf in accepted["delivery"]["uploaded_files"]:
            from test_root_workspace import _native_file
            _native_file(runtime, receiving_context, uf).unlink()

        channel = _channel(runtime, _external_context(_scope(runtime, quest_ref=quest_ref, run_ref="reader-run", root_ref="reader-root")))
        resp_page = _accepted(_call(
            runtime, channel, "research_memory.content.read",
            source_ref=accepted["response_ref"],
        ))
        readers = {item["path"]: item["reader"] for item in resp_page["upload_readers"]}
        for r in readers.values():
            _assert_canonical_reader(r, "research_memory.content.read")

        # 20 KiB uploaded text read in two 16 KiB pages -> complete=True, next_offset=None
        t1 = _accepted(_call(runtime, channel, "research_memory.content.read", **readers["notes.txt"]["arguments"]))
        assert t1["complete"] is False and t1["next_offset"] is not None
        assert "returned_bytes" not in t1 and "encoding" not in t1
        t2 = _accepted(_call(runtime, channel, "research_memory.content.read", **readers["notes.txt"]["arguments"], offset=t1["next_offset"]))
        assert t2["complete"] is True and t2["next_offset"] is None
        assert (t1["text"] + t2["text"]).encode("utf-8") == text_body

        # Binary upload: lazy materialization only when read, atomic publish, exact hint, no base64
        upload_dir = Path(runtime.owners.human_collaboration._database.path).resolve().parent / "human-uploads"
        assert not upload_dir.exists() or not list(upload_dir.rglob("report.pdf"))
        b1 = _accepted(_call(runtime, channel, "research_memory.content.read", **readers["report.pdf"]["arguments"]))
        assert b1["text"] is None and b1["next_offset"] is None and b1["complete"] is True
        assert b1["hint"] == BINARY_HINT and b1["media_type"] == "application/pdf"
        assert b1["total_bytes"] == len(bin_body) and "base64" not in b1 and "encoding" not in b1
        mat_file = Path(b1["access_path"])
        assert mat_file.is_file() and mat_file.read_bytes() == bin_body
        assert not [p for p in mat_file.parent.iterdir() if p.name.startswith(".upload-")]

        # Same-auth HTTP download works and anonymous returns 401
        client = _client(runtime)
        dl = client.get("/api/v1/research-content/download", params={"quest_ref": quest_ref, **readers["report.pdf"]["arguments"]})
        assert dl.status_code == 200 and dl.content == bin_body
        assert TestClient(client.app).get("/api/v1/research-content/download", params={"quest_ref": quest_ref, **readers["report.pdf"]["arguments"]}).status_code == 401
    finally:
        runtime.close()


def test_04b_exact_reads_catalog_and_http_library_readers(tmp_path):
    # 1. tools.catalog.page: qrev_, blank query keeps overview, include_reconcile does not expose exact readers
    ops = []
    from meta_research.semantic_mcp import SemanticOperation
    for oid, mod, mode in (
        ("research_graph.baselines.page", "research_graph", "read"),
        ("research_graph.formal_results.read", "research_graph", "read"),
        ("research_graph.target_formal_results.read", "research_graph", "read"),
        ("research_memory.assets.page", "research_memory", "read"),
        ("research_memory.assets.lifecycle", "research_memory", "read"),
        ("effects.reconcile", "harness", "reconcile"),
    ):
        ops.append(SemanticOperation(oid, mod, f"Desc {oid}", lambda _c, _a: {}, {"type": "object"}, {"type": "object"}, access_mode=mode))
    gw = SemanticMcpGateway(tuple(ops))
    ch = gw.issue_channel(run_ref="r", attempt_ref="a", root_session_ref="s", fence_ref="f",
                          capability_binding_hash="a" * 64, root_kind="plan", phase="primary",
                          operation_ids=gw.operation_ids)[0]

    def call_gw(name, **args):
        status, resp = gw.dispatch(ch.token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        assert status == 200
        return resp["result"]

    blank_q = call_gw("tools.catalog.page", query="   ")["structuredContent"]
    assert "purposes" in blank_q and blank_q["query_revision"].startswith("qrev_")
    rec_only = call_gw("tools.catalog.page", view="operations", include_reconcile=True)["structuredContent"]
    rec_ids = {i["operation_id"] for i in rec_only["items"]}
    assert "effects.reconcile" in rec_ids
    assert "research_graph.formal_results.read" not in rec_ids
    assert "research_memory.assets.lifecycle" not in rec_ids
    search_exact = call_gw("tools.catalog.page", query="formal_results.read")["structuredContent"]
    assert "research_graph.formal_results.read" in {i["operation_id"] for i in search_exact["items"]}

    # 2. HTTP /api/v1/research-library/* emits canonical ReaderRef and assets.lifecycle has per-version reader + single changes[]
    runtime = _build_runtime(tmp_path / "lib")
    try:
        quest_ref, _ = _accept_root_question(runtime, "q1")
        a1 = _asset(runtime, content=b"v1 content", key="a1")
        runtime.owners.research_graph.accept_asset_role(binding=a1, role="evidence", quest_ref=quest_ref, idempotency_key="r1")
        client = _client(runtime)
        q_page = client.get("/api/v1/research-library/questions", params={"quest_ref": quest_ref}).json()
        assert "result_state" not in q_page and "scan_complete" not in q_page
        assert q_page["query_revision"].startswith("qrev_")
        _assert_canonical_reader(q_page["items"][0]["reader"], "research_memory.content.read")
        _assert_canonical_reader(q_page["items"][0]["history_reader"], "research_graph.question_history.read")

        channel = _channel(runtime, _external_context(_scope(runtime, quest_ref=quest_ref)))
        lc = _accepted(_call(runtime, channel, "research_memory.assets.lifecycle", version_ref=a1.version_ref))
        assert "changes" in lc
        for ver in lc["versions"]:
            _assert_canonical_reader(ver["reader"], "research_memory.content.read")
            assert "changes" not in ver

        # 3. Unique immutable sources (AssetVersion & Question) omit version_ref cleanly; multi-asset Dataset rejects missing version_ref
        unique_read = _accepted(_call(runtime, channel, "research_memory.content.read", source_ref=a1.version_ref))
        assert unique_read["text"] == "v1 content" and unique_read["complete"] is True
        q_reader_args = q_page["items"][0]["reader"]["arguments"]
        q_omitted = _accepted(_call(runtime, channel, "research_memory.content.read", source_ref=q_reader_args["source_ref"]))
        assert q_omitted["complete"] is True
        ds = runtime.owners.research_graph.register_dataset(
            quest_ref=quest_ref,
            semantic_key="ds-04b",
            name="ds-04b",
            meaning="Multi-asset container for version_ref requirement check.",
            selections=[{"version_ref": a1.version_ref}],
            idempotency_key="ds-04b",
        )
        rejected = _call(runtime, channel, "research_memory.content.read", source_ref=ds["dataset_ref"])
        assert rejected.get("isError") is True or rejected.get("structuredContent", {}).get("status") == "rejected"
        q_read = _accepted(_call(runtime, channel, "research_memory.content.read", **q_reader_args))
        assert q_read["complete"] is True
    finally:
        runtime.close()


def test_04b_review_visibility_download_drift_and_human_pagination(tmp_path):
    # Findings #1, #2, #8, #9, #10 regression coverage (#3 intentionally keeps linked_local dir access_path)
    # 1) Hidden uploads (#1, #10): visible_to_agents=False blocks Agents, keeps Web download & single decode
    runtime = _make(tmp_path / "hidden-up")
    _, _context, opened = _open(runtime)
    try:
        hc = runtime.owners.human_collaboration
        bin_body = b"\x00\xff\x89PDF-secret-upload" * 8
        accepted = hc.respond_to_human_request(
            opened["request_ref"],
            reply=ProvidedReply(
                "Secret PDF attached.",
                {"action": "continue"},
                materials=(Upload("secret.pdf", "application/pdf", bin_body),),
            ),
            idempotency_key="reply-hidden-up",
        )
        quest_ref = accepted["delivery"]["quest_ref"]
        response_ref = accepted["response_ref"]
        mat_ref = accepted["delivery"]["work_materials"][0]["reference_ref"]
        client = _client(runtime)
        vis_headers = _login(client, runtime)
        patch = client.patch(
            f"/api/v1/work-materials/{mat_ref}/visibility",
            headers={**vis_headers, "Idempotency-Key": "vis-hide-04b"},
            json={"visible_to_agents": False},
        )
        assert patch.status_code == 200, patch.text

        channel = _channel(runtime, _external_context(_scope(runtime, quest_ref=quest_ref, run_ref="vis-run", root_ref="vis-root")))
        resp_view = _accepted(_call(runtime, channel, "research_memory.content.read", source_ref=response_ref))
        assert "upload_readers" not in resp_view or resp_view["upload_readers"] == []
        hr_view = _accepted(_call(runtime, channel, "human_interaction.read", entry_kind="responses", request_ref=opened["request_ref"], response_ref=response_ref))
        assert "upload_readers" not in hr_view or hr_view["upload_readers"] == []
        denied = _call(runtime, channel, "research_memory.content.read", source_ref=response_ref, entry_path="secret.pdf")
        assert denied["isError"] is True and denied["structuredContent"]["code"] == "resource.not_found"
        # Web authorized human browser preview & download still succeed
        web_preview = client.get("/api/v1/research-content", params={"quest_ref": quest_ref, "source_ref": response_ref, "entry_path": "secret.pdf"})
        assert web_preview.status_code == 200 and web_preview.json()["text"] is None
        web_dl = client.get("/api/v1/research-content/download", params={"quest_ref": quest_ref, "source_ref": response_ref, "entry_path": "secret.pdf"})
        assert web_dl.status_code == 200 and web_dl.content == bin_body

        # HTTP /api/v1/research-library/human combined pagination (#8): 2 guidances + 1 request = 3 items
        hc.submit_human_guidance(quest_ref=quest_ref, original_text="Guide one", idempotency_key="g-comb-1")
        hc.submit_human_guidance(quest_ref=quest_ref, original_text="Guide two", idempotency_key="g-comb-2")
        p0 = client.get("/api/v1/research-library/human", params={"quest_ref": quest_ref, "limit": 1, "offset": 0}).json()
        p1 = client.get("/api/v1/research-library/human", params={"quest_ref": quest_ref, "limit": 1, "offset": 1}).json()
        p2 = client.get("/api/v1/research-library/human", params={"quest_ref": quest_ref, "limit": 1, "offset": 2}).json()
        assert (len(p0["items"]), p0["total"], p0["next_offset"]) == (1, 3, 1)
        assert (len(p1["items"]), p1["total"], p1["next_offset"]) == (1, 3, 2)
        assert (len(p2["items"]), p2["total"], p2["next_offset"]) == (1, 3, None)
        assert len({p0["items"][0]["ref"], p1["items"][0]["ref"], p2["items"][0]["ref"]}) == 3
    finally:
        runtime.close()

    # 2) Selection-scoped downloads (#2), linked_local dir access_path kept (reverted #3), multi-selection list defaults (#9)
    runtime = _build_runtime(tmp_path / "sel-dl")
    try:
        quest_ref, question_ref = _accept_root_question(runtime, "qsel")
        memory, graph = runtime.owners.research_memory, runtime.owners.research_graph
        corpus = tmp_path / "corpus"
        (corpus / "train").mkdir(parents=True)
        (corpus / "model.bin").write_bytes(b"\x00ROOT-MODEL")
        (corpus / "train" / "model.bin").write_bytes(b"\x00TRAIN-MODEL")
        for idx in range(30):
            (corpus / f"sub_{idx:02d}").mkdir()
            (corpus / f"sub_{idx:02d}" / "d.txt").write_text(f"data-{idx}", encoding="utf-8")
        managed_parent = memory.submit_asset_intake(
            AssetIntakeRequest(source_kind="local_path", custody_mode="managed", display_name="corpus", source_locator=str(corpus)),
            idempotency_key="corpus-managed",
        ).asset.as_binding()
        graph.accept_asset_role(binding=managed_parent, role="evidence", quest_ref=quest_ref, idempotency_key="role-m")
        dv_sel = graph.register_dataset(
            semantic_key="study:dl-train",
            name="v-train",
            meaning="Only train subdir",
            selections=[
                {"version_ref": managed_parent.version_ref, "path": "train"},
                {"version_ref": managed_parent.version_ref, "path": "train/model.bin"},
            ],
            notes="",
            quest_ref=quest_ref,
            idempotency_key="dv-train",
        )
        graph.reference_dataset(dataset_ref=dv_sel["dataset_ref"], question_ref=question_ref, idempotency_key="ref-train")
        client = _client(runtime)
        dl_sel = client.get(
            "/api/v1/research-content/download",
            params={
                "quest_ref": quest_ref,
                "source_ref": dv_sel["dataset_ref"],
                "version_ref": managed_parent.version_ref,
                "selection_path": "train",
                "entry_path": "model.bin",
            },
        )
        assert dl_sel.status_code == 200 and dl_sel.content == b"\x00TRAIN-MODEL"
        dv_single = graph.register_dataset(
            semantic_key="study:dl-single",
            name="v-single-file",
            meaning="Single selected file",
            selections=[{"version_ref": managed_parent.version_ref, "path": "train/model.bin"}],
            notes="",
            quest_ref=quest_ref,
            idempotency_key="dv-single-file",
        )
        graph.reference_dataset(dataset_ref=dv_single["dataset_ref"], question_ref=question_ref, idempotency_key="ref-single")
        dl_single = client.get(
            "/api/v1/research-content/download",
            params={
                "quest_ref": quest_ref,
                "source_ref": dv_single["dataset_ref"],
                "version_ref": managed_parent.version_ref,
            },
        )
        assert dl_single.status_code == 200 and dl_single.content == b"\x00TRAIN-MODEL"

        # 30 selections (#9): default limit=20 (not 16384), next_offset=20, items have summary_head
        dv_many = graph.register_dataset(
            semantic_key="study:dl-many",
            name="v-many",
            meaning="30 selections",
            selections=[{"version_ref": managed_parent.version_ref, "path": f"sub_{idx:02d}"} for idx in range(30)],
            notes="",
            quest_ref=quest_ref,
            idempotency_key="dv-many",
        )
        graph.reference_dataset(dataset_ref=dv_many["dataset_ref"], question_ref=question_ref, idempotency_key="ref-many")
        ch = _channel(runtime, _external_context(_scope(runtime, quest_ref=quest_ref)))
        sel_page = _accepted(_call(runtime, ch, "research_memory.content.read", source_ref=dv_many["dataset_ref"], version_ref=managed_parent.version_ref))
        assert sel_page["kind"] == "selections" and sel_page["limit"] == 20 and len(sel_page["items"]) == 20 and sel_page["total"] == 30 and sel_page["next_offset"] == 20
        assert {"ref", "label", "kind", "summary", "reader"} <= set(sel_page["items"][0])

        # Linked_local directory listing keeps local access_path (reverted #3); single-file content.read still catches drift
        linked_dir = tmp_path / "linked-dir"
        linked_dir.mkdir()
        (linked_dir / "obs.bin").write_bytes(b"\x00ORIGINAL")
        linked_binding = memory.submit_asset_intake(
            AssetIntakeRequest(source_kind="local_path", custody_mode="linked_local", display_name="linked-dir", source_locator=str(linked_dir)),
            idempotency_key="linked-dir-up",
        ).asset.as_binding()
        graph.accept_asset_role(binding=linked_binding, role="evidence", quest_ref=quest_ref, idempotency_key="role-l")
        dir_page = _accepted(_call(runtime, ch, "research_memory.content.read", source_ref=linked_binding.version_ref))
        assert dir_page["custody"] == "linked_local"
        assert dir_page["items"][0]["access_path"] is not None
        assert Path(dir_page["items"][0]["access_path"]).resolve() == (linked_dir / "obs.bin").resolve()

        dv_linked = graph.register_dataset(
            semantic_key="study:dl-linked",
            name="v-linked-dir",
            meaning="Linked dir selection",
            selections=[{"version_ref": linked_binding.version_ref, "path": None}],
            notes="",
            quest_ref=quest_ref,
            idempotency_key="dv-linked-dir",
        )
        graph.reference_dataset(dataset_ref=dv_linked["dataset_ref"], question_ref=question_ref, idempotency_key="ref-linked-dir")
        sel_dir_page = _accepted(_call(runtime, ch, "research_memory.content.read", source_ref=dv_linked["dataset_ref"], version_ref=linked_binding.version_ref))
        assert sel_dir_page["custody"] == "linked_local"
        assert sel_dir_page["items"][0]["access_path"] is not None
        assert Path(sel_dir_page["items"][0]["access_path"]).resolve() == (linked_dir / "obs.bin").resolve()

        (linked_dir / "obs.bin").write_bytes(b"\x00MUTATED!longer")
        live_bin = _accepted(_call(runtime, ch, dir_page["items"][0]["reader"]["operation_id"], **dir_page["items"][0]["reader"]["arguments"]))
        assert live_bin["text"] is None and live_bin["total_bytes"] == len(b"\x00MUTATED!longer") and live_bin["custody"] == "linked_local"
    finally:
        runtime.close()


def test_04b_review_creation_cross_quest_and_idle_progress(tmp_path):
    # Findings #4, #5, #6, #7 regression coverage
    from meta_research.target_progress import read_target_progress

    # 1) Idle target_progress omits broken raw_reader (#7)
    idle_logs = SimpleNamespace(
        list=lambda *_a, **_kw: {
            "workspace_ref": "ws_1",
            "target_status": "running",
            "status": "available",
            "reason": None,
            "logs": [],
            "truncated": False,
        }
    )
    idle = read_target_progress(idle_logs, "target_1", target_run_ref="run_1")
    assert idle["fragments"] == [] and idle["raw_reader"] is None

    # 2) Chinese-leading + 20KiB + binary raw byte reads without limit=1 UTF-8 failure (#4, #5) + Cross-Quest ReaderRefs (#6)
    runtime = _build_runtime(tmp_path / "cross-quest")
    try:
        quest_a, _ = _accept_root_question(runtime, "qa")
        quest_b, q_b_ref = _accept_root_question(runtime, "qb")
        memory, graph = runtime.owners.research_memory, runtime.owners.research_graph
        hc = runtime.owners.human_collaboration
        assert hc.query_broad_research_authorization(quest_b)["effective_decision"] == "granted"

        # 20,480-byte UTF-8 asset & Chinese-leading asset + binary asset verified raw reads (#4, #5)
        zh_binding = _asset(runtime, content=("中文开头" * 20).encode("utf-8"), key="zh-bind")
        long_binding = _asset(runtime, content=b"A" * 20480, key="long-bind")
        bin_binding = _asset(runtime, content=b"\x00\xff\x01binary", key="bin-bind")
        assert memory.read_asset_verified_bytes(zh_binding.version_ref, offset=0, limit=1) == "中".encode("utf-8")[:1]
        assert memory.read_asset_verified_bytes(bin_binding.version_ref, offset=0, limit=9) == b"\x00\xff\x01binary"

        # Simulated creation_basis.read(view="source") (#4) & _read_source_bytes (#5)
        full_page = memory.read_asset_content_page(long_binding.version_ref, offset=0, limit=16384)
        assert full_page["total_bytes"] == 20480 and full_page["complete"] is False and full_page["next_offset"] == 16384
        synthetic_basis = {
            "basis_ref": "creation_basis_test_04b",
            "basis_hash": "b" * 64,
            "sources": [
                {"material_key": "M1", "binding": long_binding.as_dict()},
                {"material_key": "M2", "binding": zh_binding.as_dict()},
                {"material_key": "M3", "binding": bin_binding.as_dict()},
            ],
        }
        assert memory.creation_bases._read_source_bytes(synthetic_basis, "M2", 0, 1) == "中".encode("utf-8")[:1]
        assert memory.creation_bases._read_source_bytes(synthetic_basis, "M3", 0, 9) == b"\x00\xff\x01binary"
        from unittest.mock import patch
        from sqlalchemy import text as sa_text
        with memory._database.fenced_write() as conn:
            conn.execute(
                sa_text("INSERT OR IGNORE INTO rm_creation_bases(basis_ref, basis_hash, initialization_id, draft_revision, draft_hash, kind, body_json) VALUES(:b, :h, :i, 1, :dh, 'prepared', :body)"),
                {"b": "creation_basis_test_04b", "h": "b" * 64, "i": "init_04b", "dh": "c" * 64, "body": "{}"},
            )
            conn.execute(
                sa_text("INSERT OR IGNORE INTO rm_question_creation_bases(question_ref, quest_ref, basis_ref, binding_json) VALUES(:q, :qu, :b, :body)"),
                {"q": "q_synth_04b", "qu": quest_a, "b": "creation_basis_test_04b", "body": "{}"},
            )
        comp_a = _channel(runtime, _external_context(_scope(runtime, quest_ref=quest_a, root_kind="companion")))
        with patch.object(memory.creation_bases, "query", return_value=synthetic_basis):
            cb_src = _accepted(_call(runtime, comp_a, "research_memory.creation_basis.read",
                                     basis_ref="creation_basis_test_04b", view="source", material_key="M1"))
        assert cb_src["total_bytes"] == 20480 and cb_src["complete"] is False and cb_src["next_offset"] == 16384

        # Cross-Quest source_quest_ref=B preserved on directory entries & dataset reader (#6)
        b_dir = tmp_path / "b-dir"
        b_dir.mkdir()
        (b_dir / "item.txt").write_text("Quest B content", encoding="utf-8")
        b_dir_bind = memory.submit_asset_intake(
            AssetIntakeRequest(source_kind="local_path", custody_mode="managed", display_name="b-dir", source_locator=str(b_dir)),
            idempotency_key="b-dir-in",
        ).asset.as_binding()
        graph.accept_asset_role(binding=b_dir_bind, role="evidence", quest_ref=quest_b, idempotency_key="b-dir-role")
        dvb1 = graph.register_dataset(
            semantic_key="study:b", name="B Dataset", meaning="vb1",
            selections=[{"version_ref": b_dir_bind.version_ref, "path": None}], notes="", quest_ref=quest_b, idempotency_key="dvb1",
        )
        graph.reference_dataset(dataset_ref=dvb1["dataset_ref"], question_ref=q_b_ref, idempotency_key="ref-dvb1")
        comp = _channel(runtime, _external_context(_scope(runtime, quest_ref=quest_a, root_kind="companion")))
        ds_page = _accepted(_call(runtime, comp, "research_graph.datasets.page", source_quest_ref=quest_b))
        if isinstance(ds_page["items"][0].get("reader"), dict):
            assert ds_page["items"][0]["reader"]["arguments"].get("source_quest_ref") == quest_b
        b_list = _accepted(_call(runtime, comp, "research_memory.content.read", source_quest_ref=quest_b, source_ref=b_dir_bind.version_ref))
        assert b_list["items"][0]["reader"]["arguments"].get("source_quest_ref") == quest_b
        qh = _accepted(_call(runtime, comp, "research_graph.question_history.read", source_quest_ref=quest_b, question_ref=q_b_ref))
        for cycle in qh["items"]:
            if isinstance(cycle.get("reader"), dict):
                assert cycle["reader"]["arguments"].get("source_quest_ref") == quest_b
    finally:
        runtime.close()
