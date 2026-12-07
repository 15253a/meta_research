"""Regression tests for first-creation schema simplification, normalization, and 1-shot repair."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

from jsonschema import Draft202012Validator
import pytest

from meta_research.companion import CodexCompanionAdapter
from meta_research.creation_basis import (
    CreationBasisMemory,
    CreationValidationError,
    FirstQuestionSynthesisRequest,
    InitializationUnderstandingRequest,
    InitializationUnderstandingResult,
    UNDERSTANDING_FIELDS,
    empty_manifest,
    empty_understanding,
    first_creation_instructions,
    revision_schema,
    understanding_schema,
    validate_reference_understanding,
    validate_revision_payload,
)
from meta_research.creation_inputs import CreationAnchor, CreationInputIdentity, MaterialSet
from meta_research.owners.common import OwnerConflict
from meta_research.quest_drafting import IntentTurnRequest


QUESTION = {
    "title": "Evaluate baseline transfer under low-temperature shift",
    "unknown_statement": "Does recalibration preserve accuracy under cold shift?",
    "answer_shape": "Controlled ablation across room and cold conditions.",
    "applicability_scope": "Benchmarked sensor calibration pipeline.",
    "background_context": "Initial repository contains room-condition calibration scripts only.",
    "requirements_constraints": "Keep raw data read-only and report failure bounds.",
}


def _make_inputs(tmp_path: Path, *, with_second_file: bool = False):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir(exist_ok=True)
    (repo_dir / "README.md").write_text("# Calibration Repo\nRoom baseline only.\n", encoding="utf-8")
    anchor = CreationAnchor("quest_initialization", "quest_init_playbook_a", None, 1, "a" * 64)
    refs = [
        {
            "reference_ref": "material:dir_playbook_a",
            "submission_ref": "sub:1",
            "source": {"kind": "directory", "absolute_path": str(repo_dir)},
            "description": "User repository",
        }
    ]
    if with_second_file:
        extra = tmp_path / "notes.txt"
        extra.write_text("Preliminary observations.\n", encoding="utf-8")
        refs.append(
            {
                "reference_ref": "material:file_notes",
                "submission_ref": "sub:1",
                "source": {"kind": "file", "absolute_path": str(extra)},
                "description": "Extra notes",
            }
        )
    inputs = MaterialSet(anchor, tuple(refs))
    identity = CreationInputIdentity(anchor, inputs.set_hash, ())
    return inputs, identity, repo_dir


class _FakeProtectedWork:
    """Pure-Python stub matching ProtectedCreation interface for companion unit tests."""

    def __init__(self, inputs: MaterialSet, operation_ref: str, work_dir: Path) -> None:
        self.inputs = inputs
        self.work_directory = work_dir
        self.work_directory.mkdir(parents=True, exist_ok=True)
        self.binding = SimpleNamespace(
            location=SimpleNamespace(
                root_kind="companion",
                quest_ref=None,
                cycle_ref=None,
                context_generation=None,
                root_session_ref="root-session-1",
                workspace_ref="ws:1",
                directory=work_dir,
            ),
            directory=work_dir,
            seal=lambda: {"workspace_ref": "ws:1"},
        )
        self.operation = SimpleNamespace(
            operation_ref=operation_ref,
            fence_ref="fence-1",
            binding_hash="b" * 64,
            inputs=inputs,
            identity=lambda: CreationInputIdentity(inputs.anchor, inputs.set_hash, ()),
        )
        self.execution_binding = {
            "operation_ref": operation_ref,
            "fence_ref": "fence-1",
            "binding_hash": "b" * 64,
            "work_ref": "creation_work:test",
            "work_directory": str(work_dir),
            "runtime_contract": "host-direct-v1",
        }
        self.sealed_identity = None
        self.completed_calls = 0
        self.seal_calls = 0
        self.fail_calls: list[bool] = []
        self.revoked = 0
        self.bound_context = None
        self.bound_reassessment = None

    def channel(self, extra=()):
        return SimpleNamespace(
            url="http://localhost/mcp",
            token="tok-1",
            scope_binding_hash="b" * 64,
            operation_ids=(
                "tools.catalog.page",
                "research_workspace.materials.discover",
                "research_workspace.materials.read",
                "research_workspace.materials.copy",
                "effects.reconcile",
                *extra,
            ),
        )

    def bind_context_readers(self, basis, literature):
        self.bound_context = (basis, literature)

    def bind_reassessment_readers(self, reassessment):
        self.bound_reassessment = reassessment

    def completed_handoff(self):
        self.completed_calls += 1

    def seal(self):
        self.seal_calls += 1
        self.sealed_identity = self.operation.identity()
        return self.sealed_identity

    def request_stop(self):
        return {"status": "completed" if self.completed_calls else "stopped", "descendants_ended": True}

    def fail(self, *, unknown_outcome=False):
        self.fail_calls.append(unknown_outcome)

    def _revoke(self):
        self.revoked += 1


class _FakeWorkspaces:
    def __init__(self, work_root: Path, *, metadata_map=None) -> None:
        self.work_root = work_root
        self.server_files = None
        self.created_works: list[_FakeProtectedWork] = []
        self._metadata_map = metadata_map or {}
        self._hc = SimpleNamespace(
            _research_memory=SimpleNamespace(
                read_literature_snapshot_metadata=lambda snap_ref: self._metadata_map[snap_ref],
            )
        )

    def bind_initialization(self, initialization_id, root_session_ref):
        directory = self.work_root / "init"
        directory.mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(
            directory=directory,
            location=SimpleNamespace(initialization_id=initialization_id),
        )

    def bind_manual_creation(self, context_ref, root_session_ref, generation):
        directory = self.work_root / "manual"
        directory.mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(
            directory=directory,
            location=SimpleNamespace(initialization_id="quest_init_playbook_a"),
        )

    def protected_creation(self, binding, inputs, *, operation_ref):
        work = _FakeProtectedWork(inputs, operation_ref, self.work_root / f"work-{len(self.created_works)}")
        self.created_works.append(work)
        return work


def test_playbook_a_exact_failure_payload_normalizes_and_succeeds(tmp_path):
    inputs, identity, _ = _make_inputs(tmp_path)
    # Exact failure pattern observed in real Playbook A run:
    # 1) Duplicate coverage entries for the same directory (partial + unread)
    # 2) gaps[0].sources citing quest_init_... (user brief self-citation)
    playbook_a_payload = {
        "material_composition": [
            {
                "ref": "comp-1",
                "text": "Repository contains README.md and calibration scripts.",
                "kind": "reported_work",
                "conditions": [],
                "sources": [{"witness_ref": "material:dir_playbook_a", "location": "README.md:1-2"}],
            }
        ],
        "work_already_done": [],
        "claims_and_conditions": [],
        "conflicts": [],
        "gaps": [
            {
                "ref": "gap-1",
                "text": "No cold-shift benchmark has been implemented yet.",
                "kind": "agent_inference",
                "conditions": [],
                "sources": [{"witness_ref": "quest_init_playbook_a", "location": "user_brief"}],
            }
        ],
        "unfinished_questions": [],
        "coverage": [
            {
                "material_key": "material:dir_playbook_a",
                "kind": "partial",
                "read_ranges": [{"witness_ref": "material:dir_playbook_a", "location": "README.md:1-2"}],
                "unread_description": "Only checked top-level README.",
            },
            {
                "material_key": "material:dir_playbook_a",
                "kind": "unread",
                "read_ranges": [],
                "unread_description": "Remaining scripts and data files not read.",
            },
        ],
        "selection": [],
    }

    normalized = validate_reference_understanding(playbook_a_payload, inputs, identity, None)
    assert len(normalized["coverage"]) == 1
    cov = normalized["coverage"][0]
    assert cov["material_key"] == "material:dir_playbook_a"
    assert cov["kind"] == "partial"
    assert cov["unread_description"] == "Only checked top-level README.；Remaining scripts and data files not read."
    assert cov["read_ranges"] == [{"witness_ref": "material:dir_playbook_a", "location": "README.md:1-2"}]
    # Draft self-citation dropped cleanly instead of rejecting.
    assert normalized["gaps"][0]["sources"] == []
    assert normalized["selection"] == []


def test_lightweight_normalization_autofills_downgrades_dedupes_and_upgrades(tmp_path):
    inputs, identity, _ = _make_inputs(tmp_path, with_second_file=True)
    # Lightweight output (no selection, no read_ranges, material_key citations,
    # omitted second reference, directory marked read, duplicate statement refs,
    # citation pointing to an omitted/unread file, draft self-citation).
    lightweight_payload = {
        "material_composition": [
            {
                "ref": "dup",
                "text": "Top-level directory inspected.",
                "kind": "reported_work",
                "conditions": [],
                "sources": [{"material_key": "material:dir_playbook_a", "location": "README.md:1"}],
            }
        ],
        "work_already_done": [
            {
                "ref": "dup",
                "text": "User brief notes no cold runs yet.",
                "kind": "reported_work",
                "conditions": [],
                "sources": [],
            }
        ],
        "claims_and_conditions": [
            {
                "ref": "dup",
                "text": "Preliminary note cited directly.",
                "kind": "reported_work",
                "conditions": [],
                "sources": [
                    {"material_key": "material:file_notes", "location": "notes.txt:1"},
                    {"material_key": "user_brief", "location": "brief"},
                ],
            }
        ],
        "conflicts": [],
        "gaps": [],
        "unfinished_questions": [],
        "coverage": [
            {
                "material_key": "material:dir_playbook_a",
                "kind": "read",
                "unread_description": "",
            }
            # material:file_notes intentionally omitted!
        ],
    }

    # Verify the raw lightweight payload conforms strictly to the lightweight model schema.
    Draft202012Validator(understanding_schema(references=True, lightweight=True)).validate(lightweight_payload)

    normalized = validate_reference_understanding(lightweight_payload, inputs, identity, None)
    assert normalized["selection"] == []

    # Duplicate statement refs auto-suffixed across buckets.
    refs = [
        normalized["material_composition"][0]["ref"],
        normalized["work_already_done"][0]["ref"],
        normalized["claims_and_conditions"][0]["ref"],
    ]
    assert refs == ["dup", "dup__2", "dup__3"]

    # Citations normalized to witness_ref; user_brief dropped.
    assert normalized["material_composition"][0]["sources"] == [
        {"witness_ref": "material:dir_playbook_a", "location": "README.md:1"}
    ]
    assert normalized["claims_and_conditions"][0]["sources"] == [
        {"witness_ref": "material:file_notes", "location": "notes.txt:1"}
    ]

    cov_by_key = {item["material_key"]: item for item in normalized["coverage"]}
    assert set(cov_by_key) == {"material:dir_playbook_a", "material:file_notes"}
    # Directory kind='read' auto-downgraded to 'partial' with truthful non-empty unread_description.
    assert cov_by_key["material:dir_playbook_a"]["kind"] == "partial"
    assert cov_by_key["material:dir_playbook_a"]["unread_description"].strip()
    # Omitted material:file_notes was auto-filled as unread, then upgraded to partial because a claim cited it.
    assert cov_by_key["material:file_notes"]["kind"] == "partial"
    assert cov_by_key["material:file_notes"]["read_ranges"] == [
        {"witness_ref": "material:file_notes", "location": "notes.txt:1"}
    ]
    assert cov_by_key["material:file_notes"]["unread_description"].strip()

    # Check pure omitted unread (uncited) stays unread with truthful default description.
    uncited_payload = copy.deepcopy(lightweight_payload)
    uncited_payload["claims_and_conditions"] = []
    uncited_norm = validate_reference_understanding(uncited_payload, inputs, identity, None)
    uncited_cov = {item["material_key"]: item for item in uncited_norm["coverage"]}
    assert uncited_cov["material:file_notes"]["kind"] == "unread"
    assert uncited_cov["material:file_notes"]["read_ranges"] == []
    assert uncited_cov["material:file_notes"]["unread_description"] == "未在初步摸底阶段展开读取。"

    # Verify citation_view works cleanly on normalized citations with read_ranges == [].
    basis_stub = {
        "basis_ref": "creation_basis_test",
        "basis_hash": "0" * 64,
        "input_identity": identity.as_dict(),
        "material_references": inputs.as_dict(),
        "inherited_evidence": [],
        "predecessor": None,
        "understanding": normalized,
        "sources": [
            {
                "material_key": "material:dir_playbook_a",
                "binding": None,
                "reference": inputs.references[0],
                "coverage": cov_by_key["material:dir_playbook_a"],
            }
        ],
    }
    memory = CreationBasisMemory(SimpleNamespace(_database=None))
    cit = memory.citation_view(basis_stub, normalized["material_composition"][0]["sources"][0])
    assert cit["provenance"] == {"kind": "host_direct"}
    assert cit["material_key"] == "material:dir_playbook_a"
    views = memory.source_views(basis_stub)
    assert views[0]["coverage"]["read_ranges"] == []


def test_minimal_hard_validation_collects_all_broken_references_with_exact_field_paths(tmp_path):
    inputs, identity, _ = _make_inputs(tmp_path)
    broken = empty_understanding()
    broken["coverage"] = [
        {
            "material_key": "material:fake",
            "kind": "partial",
            "read_ranges": [],
            "unread_description": "Fake reference.",
        }
    ]
    broken["claims_and_conditions"] = [
        {
            "ref": "c1",
            "text": "Claim from forged reference.",
            "kind": "reported_work",
            "conditions": [],
            "sources": [{"material_key": "other-session", "location": "secret.txt:1"}],
        }
    ]
    broken["selection"] = [
        {
            "source": {
                "kind": "original_file",
                "reference_ref": "material:missing_sel",
                "path": "a.txt",
                "observation_ref": "obs-1",
            },
            "custody": "managed",
            "reason": "Broken selection",
        }
    ]

    with pytest.raises(CreationValidationError) as exc_info:
        validate_reference_understanding(broken, inputs, identity, None)

    err = exc_info.value
    assert isinstance(err, OwnerConflict)
    assert err.code == "creation_understanding_invalid"
    joined = "\n".join(err.validation_errors)
    assert "coverage[0].material_key" in joined
    assert "claims_and_conditions[0].sources[0]" in joined
    assert "selection[0].source.reference_ref" in joined
    assert len(err.validation_errors) == 3


def test_one_shot_same_session_repair_succeeds_and_caps_at_one_retry(tmp_path):
    inputs, _, _ = _make_inputs(tmp_path)
    workspaces = _FakeWorkspaces(tmp_path / "ws")
    adapter = CodexCompanionAdapter(tmp_path / "adapter")
    adapter.bind_workspaces(workspaces)

    # Part A: Attempt 1 returns unknown material:fake -> repair call fixes it on same native session.
    calls: list[dict[str, object]] = []

    def invoke_then_fix(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return (
                {
                    **{key: [] for key in UNDERSTANDING_FIELDS},
                    "coverage": [
                        {
                            "material_key": "material:fake",
                            "kind": "partial",
                            "unread_description": "Wrong key",
                        }
                    ],
                },
                "native-session-abc",
                "",
            )
        return (
            {
                **{key: [] for key in UNDERSTANDING_FIELDS},
                "coverage": [
                    {
                        "material_key": "material:dir_playbook_a",
                        "kind": "partial",
                        "unread_description": "Checked README.",
                    }
                ],
            },
            "native-session-abc",
            "",
        )

    adapter._invoke = invoke_then_fix
    request = InitializationUnderstandingRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Test 1-shot repair"},
        empty_manifest(),
        "job-repair-ok:understanding",
        "root-session-1",
        None,
        inputs=inputs,
    )
    result = adapter.understand_initialization(request)
    assert len(calls) == 2
    assert calls[1]["native_session_ref"] == "native-session-abc"
    assert calls[1]["job_ref"] == "job-repair-ok:understanding:repair:1"
    assert "coverage[0].material_key" in str(calls[1]["prompt"])
    assert "material:fake" in str(calls[1]["prompt"])
    work = workspaces.created_works[0]
    assert work.seal_calls == 1
    assert work.fail_calls == []
    assert result.understanding["coverage"][0]["material_key"] == "material:dir_playbook_a"
    assert result.understanding["selection"] == []

    # Part B: Both attempts fail -> stops after exactly 1 repair (2 total calls), cleans up work cleanly.
    calls_fail: list[dict[str, object]] = []

    def invoke_always_broken(**kwargs):
        calls_fail.append(kwargs)
        return (
            {
                **{key: [] for key in UNDERSTANDING_FIELDS},
                "coverage": [
                    {
                        "material_key": "material:still_fake",
                        "kind": "partial",
                        "unread_description": "Still wrong",
                    }
                ],
            },
            "native-session-fail",
            "",
        )

    adapter._invoke = invoke_always_broken
    request2 = InitializationUnderstandingRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Test repair cap"},
        empty_manifest(),
        "job-repair-cap:understanding",
        "root-session-1",
        None,
        inputs=inputs,
    )
    with pytest.raises(CreationValidationError) as fail_exc:
        adapter.understand_initialization(request2)
    assert len(calls_fail) == 2
    assert calls_fail[1]["job_ref"] == "job-repair-cap:understanding:repair:1"
    assert any("coverage[0].material_key" in item for item in fail_exc.value.validation_errors)
    failed_work = workspaces.created_works[1]
    assert failed_work.seal_calls == 0
    assert failed_work.fail_calls == [False]
    assert failed_work.revoked == 1
    assert not adapter._creation_calls


def test_lean_revision_schema_and_synthesis_one_shot_repair(tmp_path):
    inputs, identity, _ = _make_inputs(tmp_path)
    # 1. Lean revision_schema has NO understanding property.
    lean_schema = revision_schema(references=True, lightweight=True)
    assert set(lean_schema["properties"]) == {"search_assessment", "corrections"}
    assert "understanding" not in lean_schema["properties"]

    predecessor_u = empty_understanding()
    predecessor_u["coverage"] = [
        {
            "material_key": "material:dir_playbook_a",
            "kind": "partial",
            "read_ranges": [{"witness_ref": "material:dir_playbook_a", "location": "README.md:1"}],
            "unread_description": "Only README inspected.",
        }
    ]
    predecessor = {
        "basis_ref": "creation_basis_prev",
        "basis_hash": "c" * 64,
        "kind": "prepared",
        "input_identity": identity.as_dict(),
        "material_references": inputs.as_dict(),
        "understanding": predecessor_u,
        "sources": [{"material_key": "material:dir_playbook_a", "coverage": predecessor_u["coverage"][0]}],
    }
    ledger_papers = {"doi:10.1000/paper.1": {"reading": {"evidence_locators": [{"id": "loc-1"}]}}}

    # 2. Lean revision without 'understanding', empty original_sources, empty prior_statement_ref,
    #    and human-readable locator validates and preserves predecessor understanding.
    lean_revision = {
        "search_assessment": "One paper directly confirms the calibration shift.",
        "corrections": [
            {
                "prior_statement_ref": "",
                "disposition": "confirmed",
                "explanation": "Prior work reports the same cold-shift degradation.",
                "original_sources": [],
                "literature_sources": [
                    {"paper_id": "doi:10.1000/paper.1", "locator": "Section 3, Table 1"}
                ],
            }
        ],
    }
    Draft202012Validator(lean_schema).validate(lean_revision)
    norm_rev, norm_u = validate_revision_payload(
        lean_revision,
        predecessor=predecessor,
        ledger_papers=ledger_papers,
        completion="complete",
    )
    assert norm_rev == lean_revision
    assert norm_u == predecessor_u

    # 3. Real errors still caught with exact field paths.
    with pytest.raises(CreationValidationError) as empty_err:
        validate_revision_payload(
            lean_revision,
            predecessor=predecessor,
            ledger_papers=ledger_papers,
            completion="honest_empty",
        )
    assert any("corrections" in item for item in empty_err.value.validation_errors)

    bad_paper_rev = copy.deepcopy(lean_revision)
    bad_paper_rev["corrections"][0]["literature_sources"][0]["paper_id"] = "doi:10.9999/invented"
    with pytest.raises(CreationValidationError) as paper_err:
        validate_revision_payload(
            bad_paper_rev,
            predecessor=predecessor,
            ledger_papers=ledger_papers,
            completion="complete",
        )
    assert any(
        "corrections[0].literature_sources[0].paper_id" in item
        for item in paper_err.value.validation_errors
    )

    # 4. End-to-end synthesize_first_question 1-shot repair when attempt 1 invents a paper_id.
    snap_meta = {
        "completion": "complete",
        "limitations": [],
        "papers_ledger": {"papers": ledger_papers},
    }
    workspaces = _FakeWorkspaces(tmp_path / "ws-synth", metadata_map={"snap-1": snap_meta})
    adapter = CodexCompanionAdapter(tmp_path / "adapter-synth")
    adapter.bind_workspaces(workspaces)

    synth_calls: list[dict[str, object]] = []

    def fake_synth_invoke(**kwargs):
        synth_calls.append(kwargs)
        if len(synth_calls) == 1:
            return {"content": QUESTION, "revision": bad_paper_rev}, "native-synth-1", ""
        return {"content": QUESTION, "revision": lean_revision}, "native-synth-1", ""

    adapter._invoke = fake_synth_invoke
    synth_req = FirstQuestionSynthesisRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Draft with DeepFetch"},
        "job-synth-1",
        "root-session-1",
        "native-synth-1",
        predecessor,
        {"relative_root": ".creation-context", "manifest": [], "context_hash": "d" * 64},
        {"source_snapshot": {"snapshot_ref": "snap-1", "snapshot_hash": "e" * 64}, "completion": "complete"},
    )
    synth_res = adapter.synthesize_first_question(synth_req)
    assert len(synth_calls) == 2
    assert synth_calls[0]["schema"]["properties"]["revision"] == revision_schema(
        references=True, lightweight=True, original_source_keys=["M1"]
    )
    assert synth_calls[1]["job_ref"] == "job-synth-1:repair:1"
    assert synth_calls[1]["native_session_ref"] == "native-synth-1"
    assert "revision.corrections[0].literature_sources[0].paper_id" in str(synth_calls[1]["prompt"])
    assert synth_res.revision == lean_revision
    assert "understanding" not in synth_res.revision

    # 5. CreationBasisMemory.accept_revision preserves predecessor understanding on lean revision
    #    and supports legacy revision with omitted selection.
    captured_bodies: list[dict[str, object]] = []
    fake_owner = SimpleNamespace(
        _database=None,
        read_literature_snapshot_metadata=lambda snap_ref: snap_meta,
        read_literature_proposal_evidence=lambda snap_ref: {"papers_ledger": {"papers": ledger_papers}},
    )
    memory = CreationBasisMemory(fake_owner)
    memory.workspaces = SimpleNamespace(server_files=None)
    memory.require_current = lambda basis, **kwargs: inputs

    def fake_accept(body):
        captured_bodies.append(body)
        return {**body, "basis_ref": "creation_basis_rev", "basis_hash": "f" * 64}

    memory._accept = fake_accept
    snap_ref = {"snapshot_ref": "snap-1", "snapshot_hash": "e" * 64}
    accepted_lean = memory.accept_revision(predecessor, snap_ref, lean_revision)
    assert accepted_lean["kind"] == "literature_revised"
    assert accepted_lean["understanding"] == predecessor_u
    assert accepted_lean["corrections"][0]["literature_sources"][0]["locator"] == "Section 3, Table 1"
    assert accepted_lean["corrections"][0]["original_sources"] == []

    # Legacy revision with 'understanding' omitting 'selection' inherits predecessor selection cleanly.
    legacy_u = copy.deepcopy(predecessor_u)
    legacy_u.pop("selection")
    legacy_rev = {
        "understanding": legacy_u,
        "search_assessment": "Legacy format with understanding still accepted.",
        "corrections": [],
    }
    accepted_legacy = memory.accept_revision(predecessor, snap_ref, legacy_rev)
    assert accepted_legacy["kind"] == "literature_revised"
    assert accepted_legacy["understanding"]["selection"] == predecessor_u["selection"]


def test_first_time_prompt_and_guidance_hygiene_across_operations(tmp_path):
    inputs, identity, _ = _make_inputs(tmp_path)
    workspaces = _FakeWorkspaces(tmp_path / "ws-hygiene")
    adapter = CodexCompanionAdapter(tmp_path / "adapter-hygiene")
    adapter.bind_workspaces(workspaces)

    captured: list[dict[str, object]] = []

    def fake_invoke(**kwargs):
        captured.append(kwargs)
        op = kwargs["operation_name"]
        if op == "initialization-understanding":
            return (
                {
                    **{key: [] for key in UNDERSTANDING_FIELDS},
                    "coverage": [
                        {
                            "material_key": "material:dir_playbook_a",
                            "kind": "partial",
                            "unread_description": "Checked README.",
                        }
                    ],
                },
                "native-hygiene-1",
                "",
            )
        if op == "first-question-synthesis":
            rev = (
                None
                if kwargs["schema"]["properties"]["revision"] == {"type": "null"}
                else {"search_assessment": "No changes.", "corrections": []}
            )
            return {"content": QUESTION, "revision": rev}, "native-hygiene-1", ""
        payload = {"reply": "Drafting suggestion."}
        if "revision" in kwargs["schema"]["properties"]:
            payload["revision"] = {"search_assessment": "Aligned with literature.", "corrections": []}
        return payload, "native-hygiene-1", ""

    adapter._invoke = fake_invoke

    # 1. First-time initialization-understanding (reassessment=None)
    init_req = InitializationUnderstandingRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Understand repo"},
        empty_manifest(),
        "hygiene-init:understanding",
        "root-session-1",
        None,
        inputs=inputs,
    )
    adapter.understand_initialization(init_req)
    init_call = captured[-1]
    init_schema = init_call["schema"]
    assert init_schema == understanding_schema(references=True, lightweight=True, material_keys=["M1"])
    assert "selection" not in init_schema["properties"]
    assert "read_ranges" not in init_schema["properties"]["coverage"]["items"]["properties"]
    assert "witness_ref" not in json.dumps(init_schema)
    assert all(
        init_schema["properties"][field]["items"]["properties"]["sources"]["minItems"] == 0
        for field in UNDERSTANDING_FIELDS
    )

    init_prompt = str(init_call["prompt"])
    marker = "Protected creation binding and explicit guidance file locations:\n"
    init_binding = json.JSONDecoder().raw_decode(init_prompt.split(marker, 1)[1])[0]
    init_task = json.JSONDecoder().raw_decode(init_prompt[init_prompt.index("\n{") + 1:])[0]
    assert list(init_binding["guidance_files"]) == ["SKILL.md"]
    assert "direct_mcp_operations" not in init_binding
    assert "reassessment" not in init_task
    assert set(init_task["instruction_bundle"]) == {"bundle_hash", "instructions"}
    assert init_task["instruction_bundle"]["bundle_hash"] == first_creation_instructions()["bundle_hash"]
    assert "OriginalFile" not in init_prompt
    assert "temporarily copy files into work_directory to run inspection scripts" not in init_prompt
    # Companion's own prompt wrapper (excluding inlined SKILL.md prose) has zero reassessment/selection/managed_history bloat.
    inlined_skill = json.dumps(first_creation_instructions()["instructions"], ensure_ascii=False)
    prompt_wrapper = init_prompt.replace(inlined_skill, "")
    for forbidden in (
        "reassessment",
        "managed_history",
        "OriginalFile",
        "selection",
        "direct_mcp_operations",
        "temporarily copy files into work_directory to run inspection scripts",
    ):
        assert forbidden not in prompt_wrapper

    # 2. Direct first-question-synthesis: ONLY SKILL.md in guidance_files
    basis = {
        "basis_ref": "creation_basis_h",
        "basis_hash": "b" * 64,
        "kind": "prepared",
        "input_identity": identity.as_dict(),
        "material_references": inputs.as_dict(),
        "understanding": empty_understanding(),
        "sources": [],
    }
    direct_req = FirstQuestionSynthesisRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Direct synth"},
        "hygiene-synth-direct",
        "root-session-1",
        "native-hygiene-1",
        basis,
        {"relative_root": ".creation-context", "manifest": [], "context_hash": "d" * 64},
        None,
    )
    adapter.synthesize_first_question(direct_req)
    direct_binding = json.JSONDecoder().raw_decode(str(captured[-1]["prompt"]).split(marker, 1)[1])[0]
    assert list(direct_binding["guidance_files"]) == ["SKILL.md"]

    # 3. DeepFetch first-question-synthesis: SKILL.md + literature-corrections.md, lightweight revision schema
    df_req = FirstQuestionSynthesisRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "DeepFetch synth"},
        "hygiene-synth-df",
        "root-session-1",
        "native-hygiene-1",
        basis,
        {"relative_root": ".creation-context", "manifest": [], "context_hash": "d" * 64},
        {"source_snapshot": {"snapshot_ref": "snap-h", "snapshot_hash": "e" * 64}, "completion": "honest_empty"},
    )
    adapter.synthesize_first_question(df_req)
    df_call = captured[-1]
    df_binding = json.JSONDecoder().raw_decode(str(df_call["prompt"]).split(marker, 1)[1])[0]
    assert set(df_binding["guidance_files"]) == {"SKILL.md", "references/literature-corrections.md"}
    assert df_call["schema"]["properties"]["revision"] == revision_schema(
        references=True, lightweight=True, original_source_keys=["M1"]
    )

    # 4. Manual question creation reply with literature_snapshot:
    #    - with inputs: lightweight revision schema + contract/literature guidance
    #    - without inputs: no revision schema and NO references/literature-corrections.md (P0-43)
    manual_req = IntentTurnRequest(
        initialization_id=inputs.anchor.ref,
        draft_revision=1,
        draft_hash="a" * 64,
        draft={"goal": "Manual follow-up"},
        message="Draft based on literature.",
        native_session_ref="native-hygiene-1",
        job_ref="hygiene-manual-turn",
        creation_context_kind="manual_question_creation",
        creation_context_ref="manual_ctx_1",
        context_generation=1,
        root_session_ref="root-session-1",
        inputs=inputs,
        creation_basis=basis,
        context={"relative_root": ".creation-context", "manifest": [], "context_hash": "d" * 64},
        literature_snapshot={"source_snapshot": {"snapshot_ref": "snap-m", "snapshot_hash": "f" * 64}, "completion": "complete"},
    )
    adapter.reply(manual_req)
    manual_call = captured[-1]
    manual_binding = json.JSONDecoder().raw_decode(str(manual_call["prompt"]).split(marker, 1)[1])[0]
    assert set(manual_binding["guidance_files"]) == {
        "SKILL.md",
        "references/context-contract.md",
        "references/literature-corrections.md",
    }
    assert manual_call["schema"]["properties"]["revision"] == revision_schema(
        references=True, lightweight=True, original_source_keys=["M1"]
    )

    # P0-43: Manual question creation WITHOUT window materials + DeepFetch omits literature-corrections.md
    manual_no_inputs_req = IntentTurnRequest(
        initialization_id=inputs.anchor.ref,
        draft_revision=1,
        draft_hash="a" * 64,
        draft={"goal": "Manual without materials"},
        message="Draft from DeepFetch snapshot only.",
        native_session_ref="native-hygiene-1",
        job_ref="hygiene-manual-no-inputs",
        creation_context_kind="manual_question_creation",
        creation_context_ref="manual_ctx_2",
        context_generation=1,
        root_session_ref="root-session-1",
        inputs=None,
        creation_basis=None,
        context=None,
        literature_snapshot={
            "source_snapshot": {"snapshot_ref": "snap-m2", "snapshot_hash": "f" * 64},
            "completion": "complete",
            "summary": "Bounded summary.",
            "limitations": [],
            "papers": [],
        },
    )
    adapter.reply(manual_no_inputs_req)
    manual_no_inputs_call = captured[-1]
    assert "references/literature-corrections.md" not in str(manual_no_inputs_call["prompt"])
    assert "revision" not in manual_no_inputs_call["schema"]["properties"]

    # P0-43: Direct first-question-synthesis WITH inherited_literature injects literature-corrections.md
    inherited_basis = {
        **basis,
        "inherited_literature": [{"snapshot": {"snapshot_ref": "snap-old", "snapshot_hash": "1" * 64}}],
    }
    direct_inherited_req = FirstQuestionSynthesisRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Direct synth with inherited lit"},
        "hygiene-synth-inherited",
        "root-session-1",
        "native-hygiene-1",
        inherited_basis,
        {"relative_root": ".creation-context", "manifest": [], "context_hash": "d" * 64},
        None,
    )
    adapter.synthesize_first_question(direct_inherited_req)
    inherited_binding = json.JSONDecoder().raw_decode(str(captured[-1]["prompt"]).split(marker, 1)[1])[0]
    assert set(inherited_binding["guidance_files"]) == {"SKILL.md", "references/literature-corrections.md"}

    # 5. Reassessment understanding passes source-evidence.md (and literature-corrections.md only if prior_literature exists)
    def fake_reassess_invoke(**kwargs):
        captured.append(kwargs)
        delta = {
            "predecessor": {"basis_ref": "creation_basis_h", "basis_hash": "b" * 64, "kind": "prepared"},
            "change_assessment": "Refined goal only.",
            "decisions": [],
            "additions": {
                **{key: [] for key in UNDERSTANDING_FIELDS},
                "coverage": [
                    {
                        "material_key": "material:dir_playbook_a",
                        "kind": "partial",
                        "read_ranges": [],
                        "unread_description": "Only README inspected.",
                    }
                ],
                "selection": [],
            },
            "inherited_evidence": [],
            "inherited_selection_keys": [],
            "literature_decisions": [],
        }
        return delta, "native-hygiene-1", ""

    adapter._invoke = fake_reassess_invoke
    reassess_no_lit = InitializationUnderstandingRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Reassess without prior lit"},
        empty_manifest(),
        "hygiene-reassess-1",
        "root-session-1",
        "native-hygiene-1",
        inputs=inputs,
        reassessment={
            "predecessor": {"basis_ref": "creation_basis_h", "basis_hash": "b" * 64, "kind": "prepared"},
            "prior_understanding": empty_understanding(),
            "prior_literature": {},
        },
    )
    adapter.understand_initialization(reassess_no_lit)
    reassess_binding_1 = json.JSONDecoder().raw_decode(str(captured[-1]["prompt"]).split(marker, 1)[1])[0]
    assert set(reassess_binding_1["guidance_files"]) == {"SKILL.md", "references/source-evidence.md"}

    reassess_with_lit = InitializationUnderstandingRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Reassess with prior lit"},
        empty_manifest(),
        "hygiene-reassess-2",
        "root-session-1",
        "native-hygiene-1",
        inputs=inputs,
        reassessment={
            "predecessor": {"basis_ref": "creation_basis_h", "basis_hash": "b" * 64, "kind": "prepared"},
            "prior_understanding": empty_understanding(),
            "prior_literature": {"snap-1": {"snapshot": {"snapshot_ref": "snap-1", "snapshot_hash": "e" * 64}}},
        },
    )
    adapter.understand_initialization(reassess_with_lit)
    reassess_binding_2 = json.JSONDecoder().raw_decode(str(captured[-1]["prompt"]).split(marker, 1)[1])[0]
    assert set(reassess_binding_2["guidance_files"]) == {
        "SKILL.md",
        "references/source-evidence.md",
        "references/literature-corrections.md",
    }


def test_real_adapter_invoke_prompt_assembly_for_creation_p0_01_and_p1_28(tmp_path, monkeypatch):
    """P2-10: Exercise real CodexIdeaSkillAdapter._invoke prompt assembly via _invoke_once boundary."""
    from meta_research.idea_skill import CodexIdeaSkillAdapter

    inputs, _, _ = _make_inputs(tmp_path)
    workspaces = _FakeWorkspaces(tmp_path / "ws-real-invoke")
    adapter = CodexCompanionAdapter(tmp_path / "adapter-real-invoke")
    adapter.bind_workspaces(workspaces)

    seen_prompts: list[str] = []

    def fake_invoke_once(**kwargs):
        seen_prompts.append(str(kwargs["prompt"]))
        payload = {
            **{key: [] for key in UNDERSTANDING_FIELDS},
            "coverage": [
                {
                    "material_key": "material:dir_playbook_a",
                    "kind": "partial",
                    "unread_description": "Checked README.",
                }
            ],
        }
        return payload, "native-real-invoke-1", ""

    monkeypatch.setattr(adapter, "_invoke_once", fake_invoke_once)
    monkeypatch.setattr(adapter, "_invoke_durable", fake_invoke_once)
    monkeypatch.setattr(
        CodexIdeaSkillAdapter,
        "_root_capability_diagnostics",
        lambda self, **kwargs: {},
    )

    # First-creation understanding through real CodexIdeaSkillAdapter._invoke with creation channel ops
    req = InitializationUnderstandingRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Understand repo through real _invoke"},
        empty_manifest(),
        "job-real-invoke:understanding",
        "root-session-1",
        None,
        inputs=inputs,
    )
    adapter.understand_initialization(req)
    assert len(seen_prompts) == 1
    first_prompt = seen_prompts[0]
    assert 'human_interaction.read(entry_kind="materials")' not in first_prompt
    assert "research_memory.content.read" not in first_prompt
    assert "scripts/python" not in first_prompt
    assert "temporarily copy files into work_directory to run inspection scripts" not in first_prompt

    # Direct _invoke with empty authorized_operation_ids emits NO MCP tool hint
    ws_binding = workspaces.created_works[0].binding
    adapter._invoke(
        operation_name="test-no-mcp",
        prompt="Base prompt",
        schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False},
        native_session_ref=None,
        job_ref=None,
        authorized_operation_ids=(),
        workspace_binding=ws_binding,
    )
    no_mcp_prompt = seen_prompts[-1]
    assert 'human_interaction.read(entry_kind="materials")' not in no_mcp_prompt
    assert "research_memory.content.read" not in no_mcp_prompt
    assert "workspace material operations" not in no_mcp_prompt

    # Direct _invoke with Quest material grants DOES emit the Quest material hint
    adapter._invoke(
        operation_name="test-quest-mcp",
        prompt="Base prompt",
        schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False},
        native_session_ref=None,
        job_ref=None,
        authorized_operation_ids=("human_interaction.read", "research_memory.content.read"),
        workspace_binding=ws_binding,
    )
    quest_prompt = seen_prompts[-1]
    assert 'Use human_interaction.read(entry_kind="materials") and research_memory.content.read' in quest_prompt


@pytest.mark.skipif(os.name != "posix", reason="Full runtime creation work requires POSIX openat/O_NOFOLLOW")
def test_end_to_end_playbook_a_and_lean_revision_through_owners(tmp_path):
    from meta_research.composition import build_production_runtime
    from meta_research.paths import prepare_data_root
    from test_public_first_question_deepfetch import (
        DeterministicDeepFetchProvider,
        DeterministicProbe,
        RecordingAcquisitionProvider,
        _authenticate,
        _deepfetch_draft,
        _write_headers,
    )
    from test_public_work_materials import _source

    repo = tmp_path / "playbook-a-repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Playbook A Repo\nBaseline calibration only.\n", encoding="utf-8")
    (repo / "extra.py").write_text("print('unused')\n", encoding="utf-8")

    class LeanPlaybookAAdapter(CodexCompanionAdapter):
        external_model_calls = False

        def _invoke(self, **arguments):
            op = arguments["operation_name"]
            marker = "Protected creation binding and explicit guidance file locations:\n"
            binding = json.JSONDecoder().raw_decode(arguments["prompt"].split(marker, 1)[1])[0]
            ref = binding["mounted_references_summary"][0]["material_key"]
            assert ref == "M1"
            if op == "initialization-understanding":
                return (
                    {
                        "material_composition": [
                            {
                                "ref": None,
                                "text": "Repository contains README.md and extra.py.",
                                "kind": "reported_work",
                                "conditions": None,
                                "sources": [{"material_key": ref, "location": "README.md:1-2"}],
                            }
                        ],
                        "work_already_done": [],
                        "claims_and_conditions": [],
                        "conflicts": [],
                        "gaps": [
                            {
                                "ref": "g1",
                                "text": "No cold shift experiment yet.",
                                "kind": "agent_inference",
                                "conditions": [],
                                "sources": [{"witness_ref": "quest_init_self_ref", "location": "brief"}],
                            }
                        ],
                        "unfinished_questions": [],
                        "coverage": [
                            {
                                "material_key": ref,
                                "kind": "partial",
                                "unread_description": "Checked README only.",
                            },
                            {
                                "material_key": ref,
                                "kind": "unread",
                                "unread_description": "extra.py left unread.",
                            },
                        ],
                    },
                    "native-playbook-a",
                    "",
                )
            # Lean DeepFetch synthesis returning ONLY {content, revision: {search_assessment, corrections}}
            return (
                {
                    "content": QUESTION,
                    "revision": {
                        "search_assessment": "Literature confirms baseline gap.",
                        "corrections": [
                            {
                                "prior_statement_ref": "",
                                "disposition": "confirmed",
                                "explanation": "Accepted paper confirms cold-shift degradation.",
                                "original_sources": ["M1"],
                                "literature_sources": [
                                    {
                                        "paper_id": "doi:10.1000/example.one",
                                        "locator": "Section 2, Table 1",
                                    }
                                ],
                            }
                        ],
                    },
                },
                "native-playbook-a",
                "",
            )

    data_root = prepare_data_root(tmp_path / "data")
    adapter = LeanPlaybookAAdapter(data_root.root / "companion-provider")
    provider = DeterministicDeepFetchProvider()
    runtime = build_production_runtime(
        data_root,
        proposal_drafter=adapter,
        host_compute_probe=DeterministicProbe(),
        deepfetch_provider=provider,
        acquisition_provider=RecordingAcquisitionProvider(),
    )
    client, headers = _authenticate(runtime)
    try:
        opened = client.post("/api/v1/quest-initializations", headers=_write_headers(headers, "open"), json={}).json()
        init_id = opened["initialization_id"]
        human = runtime.owners.human_collaboration
        resp = client.post(
            f"/api/v1/quest-initializations/{init_id}/material-references",
            headers=_write_headers(headers, "mat"),
            json={
                "receiver": human.material_receiver("creation", init_id),
                "selections": [_source(client, repo)],
                "description": "Playbook A repo",
            },
        )
        assert resp.status_code == 201, resp.text
        probed = client.post(
            f"/api/v1/quest-initializations/{init_id}/compute-probe",
            headers=_write_headers(headers, "probe"),
            json={"selected_device_uuids": ["GPU-deepfetch-1"]},
        ).json()
        draft = _deepfetch_draft(probed)
        draft["route"] = "deepfetch"
        saved = client.put(
            f"/api/v1/quest-initializations/{init_id}/draft",
            headers=_write_headers(headers, "draft"),
            json={
                "expected_draft_revision": probed["quest_draft"]["revision"],
                "expected_draft_hash": probed["quest_draft"]["hash"],
                "draft": draft,
            },
        ).json()
        key = {"expected_draft_revision": saved["quest_draft"]["revision"], "expected_draft_hash": saved["quest_draft"]["hash"]}
        assert client.post(f"/api/v1/quest-initializations/{init_id}/acquisition-session", headers=_write_headers(headers, "acq"), json=key).status_code == 200
        assert client.post(f"/api/v1/quest-initializations/{init_id}/proposal-generations", headers=_write_headers(headers, "gen"), json=key).status_code == 202
        assert runtime.deepfetch.process_once()
        after_df = client.get(f"/api/v1/quest-initializations/{init_id}").json()
        assert after_df["deepfetch"]["status"] == "succeeded", after_df["deepfetch"]
        prepared_basis = after_df["creation_basis"]
        assert prepared_basis["kind"] == "prepared"
        assert len(prepared_basis["understanding"]["coverage"]) == 1
        assert prepared_basis["understanding"]["coverage"][0]["kind"] == "partial"
        assert "Checked README only.；extra.py left unread." == prepared_basis["understanding"]["coverage"][0]["unread_description"]
        assert prepared_basis["understanding"]["gaps"][0]["sources"] == []

        assert human.process_drafting_once()
        ready = client.get(f"/api/v1/quest-initializations/{init_id}").json()
        assert ready["proposal_generation"]["status"] == "succeeded", ready["proposal_generation"]
        revised = ready["creation_basis"]
        assert revised["kind"] == "literature_revised"
        assert revised["understanding"]["material_composition"][0]["text"] == "Repository contains README.md and extra.py."
        assert revised["corrections"][0]["literature_sources"][0]["locator"] == "Section 2, Table 1"
        assert revised["corrections"][0]["original_sources"] == [
            prepared_basis["material_references"]["references"][0]["reference_ref"]
        ]
    finally:
        client.close()
        runtime.close()


def test_short_material_aliases_dynamic_enum_optional_fields_and_codex_strict_dialect(tmp_path):
    from meta_research.creation_basis import material_alias_map
    from meta_research.idea_skill import _compile_codex_output_schema

    inputs, identity, repo_dir = _make_inputs(tmp_path, with_second_file=True)
    alias_map = material_alias_map(inputs.references)
    assert alias_map == {
        "M1": "material:dir_playbook_a",
        "M2": "material:file_notes",
    }

    # 1. Dynamic enum injection on lightweight understanding schema + Codex strict dialect compatibility.
    u_schema = understanding_schema(references=True, lightweight=True, material_keys=list(alias_map))
    _compile_codex_output_schema(u_schema)
    assert u_schema["properties"]["coverage"]["items"]["properties"]["material_key"]["enum"] == ["M1", "M2"]
    for field in UNDERSTANDING_FIELDS:
        stmt_props = u_schema["properties"][field]["items"]["properties"]
        assert stmt_props["sources"]["items"]["properties"]["material_key"]["enum"] == ["M1", "M2"]

    # Empty mounted materials use maxItems=0 (never empty enum=[]) and pass Codex strict dialect.
    u_empty_schema = understanding_schema(references=True, lightweight=True, material_keys=[])
    _compile_codex_output_schema(u_empty_schema)
    assert "enum" not in u_empty_schema["properties"]["coverage"]["items"]["properties"]["material_key"]
    assert u_empty_schema["properties"]["coverage"]["maxItems"] == 0
    assert u_empty_schema["properties"]["material_composition"]["items"]["properties"]["sources"]["maxItems"] == 0

    # Large mounted material sets (>100) avoid hitting Codex's 1000-enum ceiling and still compile cleanly.
    u_large_schema = understanding_schema(
        references=True,
        lightweight=True,
        material_keys=[f"M{i}" for i in range(1, 160)],
    )
    _compile_codex_output_schema(u_large_schema)
    assert "enum" not in u_large_schema["properties"]["coverage"]["items"]["properties"]["material_key"]

    # Mistyped hash / unknown alias is blocked at schema level.
    bad_alias_payload = {
        **{key: [] for key in UNDERSTANDING_FIELDS},
        "coverage": [
            {
                "material_key": "material:dir_playbook_a",
                "kind": "partial",
                "unread_description": "Should fail enum when aliases M1/M2 are active.",
            }
        ],
    }
    assert list(Draft202012Validator(u_schema).iter_errors(bad_alias_payload))

    # Nullable ref / conditions conform to strict wire schema; omitted ref / conditions also accepted by validator.
    alias_payload = {
        "material_composition": [
            {
                "ref": None,
                "text": "Mounted repository provides README.md.",
                "kind": "reported_work",
                "conditions": None,
                "sources": [{"material_key": "M1", "location": "README.md:1-2"}],
            },
            {
                "ref": "",
                "text": "Extra notes file holds preliminary observations.",
                "kind": "reported_work",
                "conditions": [],
                "sources": [{"material_key": "M2", "location": "notes.txt:1"}],
            },
        ],
        "work_already_done": [],
        "claims_and_conditions": [],
        "conflicts": [],
        "gaps": [
            {
                "ref": None,
                "text": "No cold-shift benchmark executed yet.",
                "kind": "agent_inference",
                "conditions": None,
                "sources": [],
            }
        ],
        "unfinished_questions": [],
        "coverage": [
            {
                "material_key": "M1",
                "kind": "partial",
                "unread_description": "Inspected README only.",
            },
            {
                "material_key": "M2",
                "kind": "read",
                "unread_description": "",
            },
        ],
    }
    Draft202012Validator(u_schema).validate(alias_payload)

    # Also verify omitted ref/conditions keys normalize cleanly in validate_reference_understanding.
    omitted_payload = copy.deepcopy(alias_payload)
    omitted_payload["gaps"][0].pop("ref")
    omitted_payload["gaps"][0].pop("conditions")

    normalized = validate_reference_understanding(omitted_payload, inputs, identity, None)
    assert normalized["material_composition"][0]["ref"] == "material_composition_1"
    assert normalized["material_composition"][0]["conditions"] == []
    assert normalized["material_composition"][1]["ref"] == "material_composition_2"
    assert normalized["gaps"][0]["ref"] == "gaps_1"
    assert normalized["gaps"][0]["conditions"] == []
    # Short aliases restored to internal material:<ref> on both sources and coverage.
    assert normalized["material_composition"][0]["sources"] == [
        {"witness_ref": "material:dir_playbook_a", "location": "README.md:1-2"}
    ]
    assert normalized["material_composition"][1]["sources"] == [
        {"witness_ref": "material:file_notes", "location": "notes.txt:1"}
    ]
    cov_by_key = {item["material_key"]: item for item in normalized["coverage"]}
    assert set(cov_by_key) == {"material:dir_playbook_a", "material:file_notes"}

    # Backward compatibility: raw reference_ref, host:<ref>, and host absolute path still resolve in both coverage & sources.
    compat_payload = {
        **{key: [] for key in UNDERSTANDING_FIELDS},
        "material_composition": [
            {
                "text": "Compat check.",
                "kind": "reported_work",
                "sources": [
                    {"material_key": "host:material:dir_playbook_a", "location": "README.md:1"},
                    {"material_key": str(repo_dir / "README.md"), "location": "README.md:1"},
                ],
            }
        ],
        "coverage": [
            {
                "material_key": str(repo_dir),
                "kind": "partial",
                "unread_description": "Path compatibility.",
            },
            {
                "material_key": "host:material:file_notes",
                "kind": "read",
                "unread_description": "",
            },
        ],
    }
    compat_norm = validate_reference_understanding(compat_payload, inputs, identity, None)
    assert {item["material_key"] for item in compat_norm["coverage"]} == {
        "material:dir_playbook_a",
        "material:file_notes",
    }
    assert [c["witness_ref"] for c in compat_norm["material_composition"][0]["sources"]] == [
        "material:dir_playbook_a",
        "material:dir_playbook_a",
    ]

    # 2. Dynamic enum on lightweight revision schema + alias restoration in validate_revision_payload.
    r_schema = revision_schema(references=True, lightweight=True, original_source_keys=list(alias_map))
    _compile_codex_output_schema(r_schema)
    assert r_schema["properties"]["corrections"]["items"]["properties"]["original_sources"]["items"]["enum"] == [
        "M1",
        "M2",
    ]
    r_empty_schema = revision_schema(references=True, lightweight=True, original_source_keys=[])
    _compile_codex_output_schema(r_empty_schema)
    assert "enum" not in r_empty_schema["properties"]["corrections"]["items"]["properties"]["original_sources"]["items"]
    assert r_empty_schema["properties"]["corrections"]["items"]["properties"]["original_sources"]["maxItems"] == 0

    predecessor = {
        "basis_ref": "creation_basis_alias_prev",
        "basis_hash": "c" * 64,
        "kind": "prepared",
        "input_identity": identity.as_dict(),
        "material_references": inputs.as_dict(),
        "understanding": normalized,
        "sources": [
            {"material_key": "material:dir_playbook_a", "coverage": cov_by_key["material:dir_playbook_a"]},
            {"material_key": "material:file_notes", "coverage": cov_by_key["material:file_notes"]},
        ],
    }
    ledger_papers = {"doi:10.1000/paper.1": {}}
    rev_with_aliases = {
        "search_assessment": "Confirmed with literature.",
        "corrections": [
            {
                "prior_statement_ref": "material_composition_1",
                "disposition": "qualified",
                "explanation": "External paper narrows calibration scope.",
                "original_sources": ["M1", "M2"],
                "literature_sources": [{"paper_id": "doi:10.1000/paper.1", "locator": "Section 2"}],
            }
        ],
    }
    Draft202012Validator(r_schema).validate(rev_with_aliases)
    norm_rev, _ = validate_revision_payload(
        rev_with_aliases,
        predecessor=predecessor,
        ledger_papers=ledger_papers,
        completion="complete",
    )
    assert norm_rev["corrections"][0]["original_sources"] == [
        "material:dir_playbook_a",
        "material:file_notes",
    ]

    # Unknown alias M9 rejected with exact field path.
    bad_rev = copy.deepcopy(rev_with_aliases)
    bad_rev["corrections"][0]["original_sources"] = ["M9"]
    with pytest.raises(CreationValidationError) as bad_rev_exc:
        validate_revision_payload(
            bad_rev,
            predecessor=predecessor,
            ledger_papers=ledger_papers,
            completion="complete",
        )
    assert any("corrections[0].original_sources[0]" in err for err in bad_rev_exc.value.validation_errors)


def test_companion_first_creation_synthesis_and_manual_reply_expose_short_aliases_and_restore_hashes(tmp_path):
    from meta_research.idea_skill import _compile_codex_output_schema

    inputs, identity, _ = _make_inputs(tmp_path, with_second_file=True)
    snap_meta = {
        "completion": "complete",
        "limitations": [],
        "papers_ledger": {"papers": {"doi:10.1000/paper.1": {}}},
    }
    workspaces = _FakeWorkspaces(tmp_path / "ws-alias", metadata_map={"snap-alias": snap_meta})
    adapter = CodexCompanionAdapter(tmp_path / "adapter-alias")
    adapter.bind_workspaces(workspaces)

    captured: list[dict[str, object]] = []

    def fake_invoke(**kwargs):
        captured.append(kwargs)
        _compile_codex_output_schema(kwargs["schema"])
        op = kwargs["operation_name"]
        if op == "initialization-understanding":
            return (
                {
                    "material_composition": [
                        {
                            "ref": None,
                            "text": "Repo and notes mounted.",
                            "kind": "reported_work",
                            "conditions": None,
                            "sources": [{"material_key": "M1", "location": "README.md:1"}],
                        }
                    ],
                    "work_already_done": [],
                    "claims_and_conditions": [],
                    "conflicts": [],
                    "gaps": [],
                    "unfinished_questions": [],
                    "coverage": [
                        {"material_key": "M1", "kind": "partial", "unread_description": "README only."},
                        {"material_key": "M2", "kind": "read", "unread_description": ""},
                    ],
                },
                "native-alias-1",
                "",
            )
        rev_body = {
            "search_assessment": "Paper qualifies M1 baseline.",
            "corrections": [
                {
                    "prior_statement_ref": "material_composition_1",
                    "disposition": "qualified",
                    "explanation": "External paper qualifies baseline.",
                    "original_sources": ["M1", "M2"],
                    "literature_sources": [{"paper_id": "doi:10.1000/paper.1", "locator": "Sec 2"}],
                }
            ],
        }
        if op == "first-question-synthesis":
            return {"content": QUESTION, "revision": rev_body}, "native-alias-1", ""
        return {"reply": "Manual follow-up draft.", "revision": rev_body}, "native-alias-1", ""

    adapter._invoke = fake_invoke

    # 1. First-time understanding uses short aliases M1/M2 in mounted_references_summary & enum schema, hides 73-char hash.
    init_req = InitializationUnderstandingRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Understand materials with short aliases"},
        empty_manifest(),
        "alias-init:understanding",
        "root-session-1",
        None,
        inputs=inputs,
    )
    init_res = adapter.understand_initialization(init_req)
    marker = "Protected creation binding and explicit guidance file locations:\n"
    init_prompt = str(captured[0]["prompt"])
    init_binding = json.JSONDecoder().raw_decode(init_prompt.split(marker, 1)[1])[0]
    assert [item["material_key"] for item in init_binding["mounted_references_summary"]] == ["M1", "M2"]
    assert all("reference_ref" not in item for item in init_binding["mounted_references_summary"])
    assert "material_references" not in init_binding
    assert init_binding["mounted_references_summary"][0]["description"] == "User repository"
    assert "material:dir_playbook_a" not in init_prompt
    assert init_res.understanding["material_composition"][0]["ref"] == "material_composition_1"
    assert init_res.understanding["material_composition"][0]["conditions"] == []
    assert init_res.understanding["material_composition"][0]["sources"] == [
        {"witness_ref": "material:dir_playbook_a", "location": "README.md:1"}
    ]
    assert {c["material_key"] for c in init_res.understanding["coverage"]} == {
        "material:dir_playbook_a",
        "material:file_notes",
    }

    basis = {
        "basis_ref": "creation_basis_alias",
        "basis_hash": "b" * 64,
        "kind": "prepared",
        "input_identity": identity.as_dict(),
        "material_references": inputs.as_dict(),
        "understanding": init_res.understanding,
        "sources": [
            {"material_key": c["material_key"], "coverage": c}
            for c in init_res.understanding["coverage"]
        ],
    }

    # 2. First-question synthesis with DeepFetch injects enum ["M1", "M2"] and restores internal hashes.
    synth_req = FirstQuestionSynthesisRequest(
        inputs.anchor.ref,
        inputs.anchor.draft_revision,
        inputs.anchor.draft_hash,
        {"goal": "Draft with aliases"},
        "alias-synth",
        "root-session-1",
        "native-alias-1",
        basis,
        {"relative_root": ".creation-context", "manifest": [], "context_hash": "d" * 64},
        {"source_snapshot": {"snapshot_ref": "snap-alias", "snapshot_hash": "e" * 64}, "completion": "complete"},
    )
    synth_res = adapter.synthesize_first_question(synth_req)
    synth_enum = captured[1]["schema"]["properties"]["revision"]["properties"]["corrections"]["items"]["properties"]["original_sources"]["items"]["enum"]
    assert synth_enum == ["M1", "M2"]
    assert synth_res.revision["corrections"][0]["original_sources"] == [
        "material:dir_playbook_a",
        "material:file_notes",
    ]

    # 3. Manual question creation reply with inputs + DeepFetch also injects enum ["M1", "M2"] and restores internal hashes.
    manual_req = IntentTurnRequest(
        initialization_id=inputs.anchor.ref,
        draft_revision=1,
        draft_hash="a" * 64,
        draft={"goal": "Manual follow-up"},
        message="Draft from DeepFetch.",
        native_session_ref="native-alias-1",
        job_ref="alias-manual-turn",
        creation_context_kind="manual_question_creation",
        creation_context_ref="manual_ctx_alias",
        context_generation=1,
        root_session_ref="root-session-1",
        inputs=inputs,
        creation_basis=basis,
        context={"relative_root": ".creation-context", "manifest": [], "context_hash": "d" * 64},
        literature_snapshot={"source_snapshot": {"snapshot_ref": "snap-alias", "snapshot_hash": "e" * 64}, "completion": "complete"},
    )
    manual_res = adapter.reply(manual_req)
    manual_enum = captured[2]["schema"]["properties"]["revision"]["properties"]["corrections"]["items"]["properties"]["original_sources"]["items"]["enum"]
    assert manual_enum == ["M1", "M2"]
    assert manual_res.revision["corrections"][0]["original_sources"] == [
        "material:dir_playbook_a",
        "material:file_notes",
    ]


def test_web_dist_index_html_assets_exist_on_disk():
    import re
    import meta_research

    dist_root = Path(meta_research.__file__).resolve().parent / "web_dist"
    index_html = (dist_root / "index.html").read_text(encoding="utf-8")
    refs = re.findall(r'(?:src|href)="(/assets/[^"]+)"', index_html)
    assert refs, "index.html must reference built /assets/* bundles"
    for rel in refs:
        asset_path = dist_root / rel.lstrip("/")
        assert asset_path.is_file() and asset_path.stat().st_size > 0, (
            f"Missing or empty built static asset referenced by web_dist/index.html: {rel}"
        )
