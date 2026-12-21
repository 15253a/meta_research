"""Ticket #11 tests for symmetric Dataset/Env 3-count/3-drawer views, Literature writes/reads, and Assets."""
from __future__ import annotations

from pathlib import Path
import re
from sqlalchemy import text

from meta_research.semantic_mcp import (
    ROOT_AGENT_DATASET_OPERATION_IDS,
    ROOT_AGENT_ENVIRONMENT_OPERATION_IDS,
    ROOT_AGENT_LITERATURE_OPERATION_IDS,
)
from test_dataset_effect_scope_recovery import _scope
from test_r9_t04c_dataset_environment_unification import (
    _make_gateway,
    _mcp_call,
    _mcp_ok,
)
from test_research_datasets import _asset, _quest, _runtime

HEX40_OR_64_RE = re.compile(r"\b[0-9a-f]{40}\b|\b[0-9a-f]{64}\b")


def _assert_zero_hex(payload: object) -> None:
    if isinstance(payload, dict):
        for k, v in payload.items():
            assert k not in {"payload_hash", "receipt", "receipt_hash", "content_hash", "manifest_hash", "asset_binding", "asset_bindings", "reading_bindings"}, f"leaked key {k}"
            _assert_zero_hex(v)
    elif isinstance(payload, list):
        for item in payload:
            _assert_zero_hex(item)
    elif isinstance(payload, str):
        assert not HEX40_OR_64_RE.search(payload), f"leaked hex digest in {payload!r}"


def _issue_t11_channel(gateway, runtime, *, quest_ref: str, run_ref: str = "t11-run"):
    scope = _scope(
        runtime,
        quest_ref=quest_ref,
        run_ref=run_ref,
        root_ref=f"{run_ref}-root",
        root_kind="idea",
    )
    channel, _ = gateway.issue_channel(
        run_ref=scope["run_ref"],
        attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"],
        fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"],
        root_kind="idea",
        phase="primary",
        operation_ids=(
            *ROOT_AGENT_DATASET_OPERATION_IDS,
            *ROOT_AGENT_ENVIRONMENT_OPERATION_IDS,
            *ROOT_AGENT_LITERATURE_OPERATION_IDS,
            "research_graph.literature.page",
            "research_memory.assets.intake",
            "research_memory.assets.page",
            "research_memory.assets.lifecycle",
            "research_memory.content.read",
            "research_graph.question_history.read",
            "effects.reconcile",
        ),
    )
    return channel


def test_datasets_and_environments_symmetric_page_and_three_drawers(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path / "ds-env-drawers")
    try:
        graph = runtime.owners.research_graph
        q1 = _quest(runtime, "q1")
        q2 = _quest(runtime, "q2")
        a1 = _asset(runtime, content=b"ds-1", key="ds-1")
        a2 = _asset(runtime, content=b"ds-2", key="ds-2")
        ap = _asset(runtime, content=b"ds-priv", key="ds-priv")
        for b in (a1, a2):
            graph.accept_asset_role(binding=b, role="evidence", quest_ref=q1.quest_ref, idempotency_key="r-" + b.version_ref)
        graph.accept_asset_role(binding=ap, role="evidence", quest_ref=q2.quest_ref, idempotency_key="r-priv")

        # Seed parent in Q1 and private parent in Q2, plus child in Q1 derived from both (only Q1 parent visible in Q1? wait: source must be accessible in Q1 so reference priv_ds or check Q2 child).
        gateway = _make_gateway(runtime)
        ch1 = _issue_t11_channel(gateway, runtime, quest_ref=q1.quest_ref, run_ref="t11-q1")

        # Register Dataset parent + derived child via minimal selections
        ds_p = _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.datasets.register",
            effect_id="ds-p", semantic_key="ds:parent", name="Parent Dataset",
            meaning="Base CIFAR observations", selections=[{"version_ref": a1.version_ref}],
        ))["result"]
        ds_c = _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.datasets.register",
            effect_id="ds-c", semantic_key="ds:child", name="Child Dataset",
            meaning="Filtered CIFAR split", selections=[{"version_ref": a2.version_ref}],
            source_dataset_refs=[ds_p["dataset_ref"]], processing="filtered split",
        ))["result"]
        # Reference with empty research_ref -> fallback to question_history.read
        _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.datasets.reference",
            effect_id="ds-ref-empty", dataset_ref=ds_p["dataset_ref"],
            question_ref=q1.question_ref, purpose="baseline data",
        ))
        # Seed a real Baseline in Q1 so non-empty research_ref resolves via resolve_quest_evidence_ref
        from meta_research.baseline_identity import resolve_baseline_method_identity
        with graph._database.write() as conn:
            baseline_ref, _ = resolve_baseline_method_identity(
                conn,
                forward={
                    "method_key": "resnet50-base",
                    "method_version": "v1",
                    "method_contract": {"description": "ResNet50 CIFAR baseline"},
                },
                quest_ref=q1.quest_ref,
                accepted_at=10.0,
            )
        _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.datasets.reference",
            effect_id="ds-ref-ev", dataset_ref=ds_p["dataset_ref"],
            question_ref=q1.question_ref, research_ref=baseline_ref, purpose="used by baseline",
        ))

        # Symmetric .page cards: ONLY topology 3 counts, main reader -> .read
        ds_page = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.datasets.page"))
        _assert_zero_hex(ds_page)
        p_card = next(item for item in ds_page["items"] if item["dataset_ref"] == ds_p["dataset_ref"])
        assert p_card["source_count"] == 0
        assert p_card["derived_count"] == 1
        assert p_card["reference_count"] == 2
        assert "selection_count" not in p_card
        assert "family_count" not in p_card
        assert p_card["reader"] == {
            "operation_id": "research_graph.datasets.read",
            "arguments": {"dataset_ref": ds_p["dataset_ref"]},
        }

        # Symmetric .read default section == "selections", no selection_readers, no counts.family
        ds_sel = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.datasets.read", dataset_ref=ds_p["dataset_ref"]))["result"]
        _assert_zero_hex(ds_sel)
        assert ds_sel["section"] == "selections"
        assert "selection_readers" not in ds_sel
        assert "family_reader" not in ds_sel
        assert ds_sel["counts"] == {"selections": 1, "references": 2, "derived": 1}
        assert ds_sel["source_count"] == 0
        assert ds_sel["sources"] == []

        # references drawer: empty research_ref -> question_history.read; non-empty research_ref -> baselines.read(baseline_ref)
        ds_refs = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.datasets.read", dataset_ref=ds_p["dataset_ref"], section="references"))["result"]
        _assert_zero_hex(ds_refs)
        empty_ref_item = next(item for item in ds_refs["items"] if not item.get("research_ref"))
        assert empty_ref_item["reader"]["operation_id"] == "research_graph.question_history.read"
        assert empty_ref_item["reader"]["arguments"]["question_ref"] == q1.question_ref
        ev_ref_item = next(item for item in ds_refs["items"] if item.get("research_ref") == baseline_ref)
        assert ev_ref_item["reader"]["operation_id"] == "research_graph.baselines.read"
        assert ev_ref_item["reader"]["arguments"]["baseline_ref"] == baseline_ref

        # derived drawer: 1-hop child
        ds_drv = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.datasets.read", dataset_ref=ds_p["dataset_ref"], section="derived"))["result"]
        _assert_zero_hex(ds_drv)
        assert [item["ref"] for item in ds_drv["items"]] == [ds_c["dataset_ref"]]

        # Missing / cross-Quest ref -> {"status": "not_found", "result": None}
        priv_ds = graph.register_dataset(
            semantic_key="ds:priv", name="Q2 Private", meaning="Hidden",
            selections=[{"version_ref": ap.version_ref, "path": None}],
            quest_ref=q2.quest_ref, idempotency_key="priv-ds-t11",
        )
        assert _mcp_ok(_mcp_call(gateway, ch1, "research_graph.datasets.read", dataset_ref=priv_ds["dataset_ref"])) == {
            "status": "not_found", "result": None,
        }
        assert _mcp_ok(_mcp_call(gateway, ch1, "research_graph.datasets.read", dataset_ref="dataset_missing")) == {
            "status": "not_found", "result": None,
        }

        # Environment symmetric checks (including `source` on .page card and empty selections allowed)
        env_p = _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.environments.register",
            effect_id="env-p", semantic_key="env:sim", name="Physics Sim",
            source="/opt/mujoco", meaning="Rigid-body simulator", selections=[],
        ))["result"]
        env_page = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.environments.page"))
        _assert_zero_hex(env_page)
        e_card = next(item for item in env_page["items"] if item["environment_ref"] == env_p["environment_ref"])
        assert e_card["source"] == "/opt/mujoco"
        assert e_card["source_count"] == 0
        assert e_card["derived_count"] == 0
        assert e_card["reference_count"] == 0
        assert "selection_count" not in e_card
        assert "family_count" not in e_card
        env_read = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.environments.read", environment_ref=env_p["environment_ref"]))["result"]
        assert env_read["section"] == "selections"
        assert env_read["counts"] == {"selections": 0, "references": 0, "derived": 0}
        assert env_read["items"] == []
    finally:
        runtime.close()


def test_literature_minimal_selections_monotonic_status_and_three_drawers(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path / "lit-t11")
    try:
        graph = runtime.owners.research_graph
        q1 = _quest(runtime, "litq1")
        q2 = _quest(runtime, "litq2")
        pdf = _asset(runtime, content=b"%PDF-1.4 fake paper", key="paper-pdf")
        note = _asset(runtime, content=b"Reading note on ResNet50", key="paper-note")
        for b in (pdf, note):
            graph.accept_asset_role(binding=b, role="evidence", quest_ref=q1.quest_ref, idempotency_key="r-" + b.version_ref)

        gateway = _make_gateway(runtime)
        ch1 = _issue_t11_channel(gateway, runtime, quest_ref=q1.quest_ref, run_ref="t11-lit")

        # Register abstract_only first, then obtained with same paper_id -> monotonic obtained!
        reg_abs = _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.literature.register",
            effect_id="lit-abs", record_ref="DOI:10.1038/S41586-024-0001",
            title="Alpha Paper", source="https://doi.org/10.1038/s41586-024-0001",
            fulltext_status="abstract_only",
        ))
        _assert_zero_hex(reg_abs)
        reg_obt = _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.literature.register",
            effect_id="lit-obt", record_ref="doi:10.1038/s41586-024-0001",
            title="Alpha Paper Full", source="https://doi.org/10.1038/s41586-024-0001",
            fulltext_status="obtained", selections=[{"version_ref": pdf.version_ref}],
        ))
        _assert_zero_hex(reg_obt)
        ref_out = _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.literature.reference",
            effect_id="lit-ref", literature_ref=reg_obt["result"]["ref"],
            question_ref=q1.question_ref, purpose="Compare domain drift baseline",
            reading_summary="Found strong calibration gap under shift",
            selections=[{"version_ref": note.version_ref}],
        ))
        _assert_zero_hex(ref_out)

        # .page(entry_kind="papers") merges canonical paper_id with monotonic fulltext_status="obtained"
        lit_page = _mcp_ok(_mcp_call(
            gateway, ch1, "research_graph.literature.page",
            entry_kind="papers", paper_id="DOI:10.1038/s41586-024-0001",
        ))
        _assert_zero_hex(lit_page)
        assert lit_page["entry_kind"] == "papers"
        assert lit_page["total"] == 1
        card = lit_page["items"][0]
        assert card["ref"] == "doi:10.1038/s41586-024-0001"
        assert card["fulltext_status"] == "obtained"
        assert card["question_count"] == 1
        assert card["judgment_count"] == 1
        assert card["reader"] == {
            "operation_id": "research_graph.literature.read",
            "arguments": {"paper_id": "doi:10.1038/s41586-024-0001"},
        }

        # .page(entry_kind="snapshots") is NOT swallowed!
        snaps = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.literature.page", entry_kind="snapshots"))
        assert snaps["entry_kind"] == "snapshots"
        assert snaps["total"] == 0
        assert snaps["items"] == []

        # .read(paper_id) 3 drawers
        j_view = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.literature.read", paper_id="DOI:10.1038/s41586-024-0001"))["result"]
        _assert_zero_hex(j_view)
        assert j_view["section"] == "judgments"
        assert j_view["counts"] == {"judgments": 1, "selections": 1, "notes": 1}
        assert j_view["items"][0]["source_kind"] == "literature_reference"

        s_view = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.literature.read", paper_id="doi:10.1038/s41586-024-0001", section="selections"))["result"]
        _assert_zero_hex(s_view)
        assert [x["version_ref"] for x in s_view["items"]] == [pdf.version_ref]

        n_view = _mcp_ok(_mcp_call(gateway, ch1, "research_graph.literature.read", paper_id="doi:10.1038/s41586-024-0001", section="notes"))["result"]
        _assert_zero_hex(n_view)
        assert [x["version_ref"] for x in n_view["items"]] == [note.version_ref]

        # Missing / cross-Quest returns {"status": "not_found", "result": None}
        ch2 = _issue_t11_channel(gateway, runtime, quest_ref=q2.quest_ref, run_ref="t11-lit-q2")
        assert _mcp_ok(_mcp_call(gateway, ch2, "research_graph.literature.read", paper_id="doi:10.1038/s41586-024-0001")) == {
            "status": "not_found", "result": None,
        }
    finally:
        runtime.close()


def test_assets_intake_page_lexical_no_n_plus_one_and_lifecycle_zero_hex(tmp_path: Path, monkeypatch) -> None:
    runtime = _runtime(tmp_path / "assets-t11")
    try:
        graph = runtime.owners.research_graph
        q1 = _quest(runtime, "aq1")
        gateway = _make_gateway(runtime)
        ch1 = _issue_t11_channel(gateway, runtime, quest_ref=q1.quest_ref, run_ref="t11-assets")

        first = _mcp_ok(_mcp_call(
            gateway, ch1, "research_memory.assets.intake",
            effect_id="intake-1",
            intake={
                "source_kind": "text",
                "custody_mode": "managed",
                "display_name": "calibration-notes.txt",
                "media_type": "text/plain",
                "text": "ResNet50 calibration drift baseline notes",
            },
        ))
        _assert_zero_hex(first)
        v1_ref = first["asset"]["version_ref"]
        a_ref = first["asset"]["asset_ref"]

        # Second version using minimal change.evidence_version_refs (correction)
        second = _mcp_ok(_mcp_call(
            gateway, ch1, "research_memory.assets.intake",
            effect_id="intake-2",
            intake={
                "asset_ref": a_ref,
                "source_kind": "text",
                "custody_mode": "managed",
                "display_name": "calibration-notes-v2.txt",
                "media_type": "text/plain",
                "text": "Updated ResNet50 notes",
                "change": {
                    "kind": "correction",
                    "predecessor_version_ref": v1_ref,
                    "expected_revision": 1,
                    "explanation": "Fixed calibration typo",
                    "error": "Typo in shift metric threshold",
                    "scope": "notes only",
                    "evidence_version_refs": [v1_ref],
                    "no_affected_work_explanation": "No formal runs consumed v1 yet.",
                },
            },
        ))
        _assert_zero_hex(second)
        v2_ref = second["asset"]["version_ref"]

        # Assert assets.page NEVER invokes per-item verify_asset_quest_scope (no N+1)
        scope_calls = []
        orig_verify = graph.verify_asset_quest_scope

        def _counting_verify(*args, **kwargs):
            scope_calls.append((args, kwargs))
            return orig_verify(*args, **kwargs)

        monkeypatch.setattr(graph, "verify_asset_quest_scope", _counting_verify)
        page = _mcp_ok(_mcp_call(gateway, ch1, "research_memory.assets.page", query="calibration-notes"))
        assert scope_calls == [], f"assets.page must not do N+1 verify_asset_quest_scope: {scope_calls}"
        _assert_zero_hex(page)
        assert page["total"] >= 1

        # Assert assets.lifecycle calls verify_asset_quest_scope EXACTLY ONCE (entry check only) and emits zero hex
        scope_calls.clear()
        lc = _mcp_ok(_mcp_call(gateway, ch1, "research_memory.assets.lifecycle", version_ref=v2_ref))
        assert len(scope_calls) == 1
        _assert_zero_hex(lc)
        assert "changes" in lc
        for ver in lc["versions"]:
            assert "changes" not in ver
    finally:
        runtime.close()
