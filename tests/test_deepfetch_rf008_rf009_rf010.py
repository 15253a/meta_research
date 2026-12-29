from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from provider_supervisor_support import closed_tree_fixture

import meta_research
from meta_research import codex_runtime
from meta_research.acquisition import AcquisitionBatchRequest, AcquisitionPaper
from meta_research.acquisition_root import CodexAcquisitionRootAdapter
from meta_research.deepfetch import CodexDeepFetchAdapter
from meta_research.harness_adapters import CodexHarnessAdapter, HarnessInvocation
from meta_research.provider_supervisor import (
    ensure_transport_key,
    read_transport_envelope,
    write_exit_receipt,
)
from meta_research.root_capabilities import (
    DEEPFETCH_SYSTEM_PROMPT,
    root_capability_profile,
)
from meta_research.system_prompt import RESEARCH_SYSTEM_PROMPT
from test_acquisition_fastpath_and_search_efficiency import (
    _AcquisitionDelegate,
    _SequenceRunner as _AcqSequenceRunner,
    _batch_request,
    _fake_codex,
)
from test_deepfetch_adapter import (
    PROTOTYPE_EMPTY_FINAL,
    PROTOTYPE_EMPTY_LEDGER,
    RecordingRunner,
    _request,
    _write_empty_v4_artifacts_if_needed,
    canonical_hash,
)
from test_harness_adapters import _RecordedRunner, _invocation

PAPERS_SCRIPT = Path(meta_research.__file__).parent / "skills/deepfetch_v4/scripts/papers.py"


def _run_papers(
    *args: str,
    env_override: dict[str, str | None] | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop("META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT", None)
    if env_override:
        for key, value in env_override.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
    return subprocess.run(
        [sys.executable, str(PAPERS_SCRIPT), *args],
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _setup_one_paper_with_reader_job(
    tmp_path: Path,
    *,
    pub_dir: Path | None = None,
    use_env_only: bool = False,
) -> tuple[Path, str, dict[str, object]]:
    out = pub_dir or (tmp_path / "public")
    env_override = {"META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT": str(out)} if use_env_only else None
    out_args = () if use_env_only else ("--out-dir", str(out))

    r = _run_papers("init", *out_args, "--topic", "Test topic", "--interpretation", "Test interp",
                    "--concept", "test", env_override=env_override)
    assert r.returncode == 0, r.stderr

    intake_path = tmp_path / "intake.json"
    intake_path.write_text(
        json.dumps(
            {
                "title": "Test Paper One",
                "doi": "10.1000/rf009-one",
                "abstract": "Detailed experimental evaluation on benchmark datasets.",
                "pre_understanding": {
                    "summary": "Abstract confirms relevance.",
                    "evidence_level": "abstract_supported",
                    "basis": [{"type": "abstract", "source": "https://example.org/p1", "locator": None}],
                    "why_included": "Core baseline paper.",
                    "uncertainty": None,
                },
            }
        ),
        encoding="utf-8",
    )
    r = _run_papers("upsert", *out_args, "--input", str(intake_path), env_override=env_override)
    assert r.returncode == 0, r.stderr
    paper_id = json.loads(r.stdout)["upserted"][0]

    html = tmp_path / "paper.html"
    html.write_text(
        "<!doctype html><html><body><article>Full text evidence for Test Paper One.</article></body></html>",
        encoding="utf-8",
    )
    r = _run_papers("register-fulltext", *out_args, "--paper-id", paper_id, "--file", str(html), env_override=env_override)
    assert r.returncode == 0, r.stderr

    r = _run_papers(
        "update-run",
        *out_args,
        "--elapsed", "12",
        "--dimension", "text_queries",
        "--dimension", "literature_roles",
        "--dimension", "citation_graph",
        "--stopping-reason", "coverage_reached",
        env_override=env_override,
    )
    assert r.returncode == 0, r.stderr

    r = _run_papers("prepare-readers", *out_args, "--task", "Evaluate Test Paper One", env_override=env_override)
    assert r.returncode == 0, r.stderr
    job_paths = sorted((out / ".deepfetch/reader-jobs").glob("*.json"))
    assert len(job_paths) == 1
    job = json.loads(job_paths[0].read_text(encoding="utf-8"))
    return out, paper_id, job


# ---------------------------------------------------------------------------
# Group 1: RF-010 (env binding, fail-fast on mismatched --out-dir, dynamic prompt)
# ---------------------------------------------------------------------------


def test_rf010_papers_cli_requires_out_dir_without_env_and_binds_env_with_fail_fast(tmp_path: Path) -> None:
    # 1. Without env var, omitting --out-dir fails.
    res = _run_papers("init", "--topic", "No env")
    assert res.returncode == 2

    # 2. With env var, mismatched --out-dir fails immediately on init without touching wrong_dir.
    pub_dir = tmp_path / "runs/abc/public"
    wrong_dir = tmp_path / "research-workspaces/abc"
    wrong_dir.mkdir(parents=True)
    env = {"META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT": str(pub_dir)}
    bad = _run_papers("init", "--out-dir", str(wrong_dir), "--topic", "Wrong dir", env_override=env)
    assert bad.returncode == 2
    assert "META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT" in bad.stderr
    assert not (wrong_dir / "papers.json").exists()

    # 3. With env var, omitting --out-dir across the full lifecycle writes to pub_dir.
    out, paper_id, job = _setup_one_paper_with_reader_job(tmp_path, pub_dir=pub_dir, use_env_only=True)
    assert out == pub_dir
    assert (pub_dir / "papers.json").is_file()

    # Mismatched --out-dir on upsert / validate / finalize is also rejected immediately.
    dummy_in = tmp_path / "dummy.json"
    dummy_in.write_text(json.dumps({"title": "X", "doi": "10.1000/x"}), encoding="utf-8")
    for subcmd_args in (
        ("upsert", "--out-dir", str(wrong_dir), "--input", str(dummy_in)),
        ("validate", "--out-dir", str(wrong_dir)),
        ("finalize", "--out-dir", str(wrong_dir)),
    ):
        mismatch = _run_papers(*subcmd_args, env_override=env)
        assert mismatch.returncode == 2, f"expected fail-fast for {subcmd_args}"
        assert "META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT" in mismatch.stderr

    # Equivalent unnormalized path (with trailing /.) succeeds.
    matching_unnormalized = str(pub_dir) + "/."
    ok_val = _run_papers("validate", "--out-dir", matching_unnormalized, env_override=env)
    assert ok_val.returncode == 0, ok_val.stderr

    # Complete lifecycle without --out-dir through apply-reader -> summary.md -> finalize.
    patch = copy.deepcopy(job["patch_template"])
    patch["reading"]["understanding_summary"] = "Verified summary."
    patch["reading"]["credibility"]["rationale"] = "Consistent evidence."
    patch_file = tmp_path / "patch.json"
    patch_file.write_text(json.dumps(patch, ensure_ascii=False), encoding="utf-8")
    assert _run_papers("apply-reader", "--result", str(patch_file), env_override=env).returncode == 0
    (pub_dir / "summary.md").write_text(f"# Summary\n\nEvidence [{paper_id}].\n", encoding="utf-8")
    fin = _run_papers("finalize", "--literature-access-mode", "oa_only", env_override=env)
    assert fin.returncode == 0, fin.stderr
    assert not (pub_dir / ".deepfetch").exists()
    # --dry-run on a finalized directory must not recreate .deepfetch/
    dry_post = _run_papers("apply-reader", "--result", str(patch_file), "--dry-run", env_override=env)
    assert dry_post.returncode == 2
    assert not (pub_dir / ".deepfetch").exists()


def test_rf010_adapter_injects_public_output_root_env_for_nondurable_durable_and_legacy_stubs(
    tmp_path: Path,
) -> None:
    # 1. 4-arg non-durable runner receives META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT
    class _EnvRunner4(RecordingRunner):
        def __init__(self) -> None:
            super().__init__(PROTOTYPE_EMPTY_FINAL)
            self.environments: list[dict[str, str] | None] = []

        def __call__(self, argv, prompt, timeout, environment=None):
            self.environments.append(environment)
            return super().__call__(argv, prompt, timeout)

    runner4 = _EnvRunner4()
    adapter4 = CodexDeepFetchAdapter(tmp_path / "p4", model_ref="gpt-test", process_runner=runner4)
    req4 = replace(_request(), runtime_binding=adapter4.runtime_binding(), job_ref="df-env-4")
    res4 = adapter4.execute(req4)
    assert res4.completion == "honest_empty"
    prompt_line4 = next(
        line.removeprefix("public_output_root=")
        for line in runner4.calls[0][1].splitlines()
        if line.startswith("public_output_root=")
    )
    assert runner4.environments[0] is not None
    assert runner4.environments[0]["META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT"] == prompt_line4

    # 2. 8-arg durable runner receives META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT
    class _EnvDurableRunner8:
        def __init__(self, workspace: Path) -> None:
            self.workspace = workspace
            self.environments: list[dict[str, str] | None] = []

        def __call__(self, *_a, **_kw):
            raise AssertionError("non-durable path should not be called")

        def run_durable_job(
            self,
            job_ref,
            argv,
            prompt,
            timeout,
            stdout_path,
            pid_path,
            supervisor_request_path,
            environment=None,
        ):
            del job_ref, timeout, pid_path, supervisor_request_path
            self.environments.append(environment)
            _write_empty_v4_artifacts_if_needed(prompt)
            result_path = Path(argv[argv.index("--output-last-message") + 1])
            result_path.write_text(json.dumps(PROTOTYPE_EMPTY_FINAL), encoding="utf-8")
            events = [
                {"type": "thread.started", "thread_id": "native-durable-env"},
                {"type": "item.completed", "item": {"id": "s1", "type": "web_search", "query": "q", "action": {"type": "search"}}},
                {"type": "item.completed", "item": {"id": "f1", "type": "web_search", "query": "u", "action": {"type": "open_page"}}},
            ]
            stdout_path.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
            _, key = ensure_transport_key(self.workspace)
            invocation = read_transport_envelope(stdout_path.parent / "invocation.json", key)
            write_exit_receipt(
                stdout_path.parent / "supervisor-exit.json",
                process_tree=closed_tree_fixture(),
                key=key,
                invocation_hash=canonical_hash(invocation),
                prompt_path=stdout_path.parent / "prompt.txt",
                schema_path=stdout_path.parent / "output-schema.json",
                stdout_path=stdout_path,
                result_path=result_path,
                returncode=0,
                input_bytes=len(prompt.encode("utf-8")),
            )
            return subprocess.CompletedProcess(argv, 0, stdout=stdout_path.read_text(encoding="utf-8"), stderr="")

    ws8 = tmp_path / "p8"
    runner8 = _EnvDurableRunner8(ws8)
    adapter8 = CodexDeepFetchAdapter(ws8, model_ref="gpt-test", process_runner=runner8)
    req8 = replace(_request(), runtime_binding=adapter8.runtime_binding(), job_ref="df-env-8")
    res8 = adapter8.execute(req8)
    assert res8.completion == "honest_empty"
    assert runner8.environments[0] is not None
    expected_pub8 = str(
        adapter8._protocol_run_root(
            adapter8._provider_execution_key("df-env-8"),
            canonical_hash(adapter8.runtime_binding().as_dict()),
        )
        / "public"
    )
    assert runner8.environments[0]["META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT"] == expected_pub8

    # 3. Legacy 3-arg non-durable runner (no environment parameter) still works without TypeError
    runner3 = RecordingRunner(PROTOTYPE_EMPTY_FINAL)
    adapter3 = CodexDeepFetchAdapter(tmp_path / "p3", model_ref="gpt-test", process_runner=runner3)
    req3 = replace(_request(), runtime_binding=adapter3.runtime_binding(), job_ref="df-env-3")
    assert adapter3.execute(req3).completion == "honest_empty"


def test_rf010_prompts_and_skill_docs_bind_dynamic_public_root_and_forbid_pwd_delivery(tmp_path: Path) -> None:
    adapter = CodexDeepFetchAdapter(tmp_path / "provider", model_ref="gpt-test")
    pub = tmp_path / "runs/r1/public"
    priv = tmp_path / "runs/r1/private"
    pub.mkdir(parents=True)
    priv.mkdir(parents=True)

    req = replace(_request(), literature_access_mode="oa_only")
    init_prompt = adapter._initial_prompt(req, public_root=pub, private_root=priv)
    assert f"public_output_root={pub}" in init_prompt.splitlines()
    assert "$PWD" in init_prompt
    assert init_prompt.endswith(f'最终调用 scripts/papers.py finalize --out-dir "{pub}" --literature-access-mode oa_only。')

    resume_req = replace(
        req,
        native_session_ref="native-1",
        human_request_resume={"effect_id": "eff-1", "request_ref": "hr-1"},
    )
    resume_prompt = adapter._human_request_resume_prompt(resume_req, public_root=pub, private_root=priv)
    assert f"public_output_root={pub}" in resume_prompt.splitlines()
    assert "$PWD" in resume_prompt
    assert resume_prompt.endswith(f'最终调用 scripts/papers.py finalize --out-dir "{pub}" --literature-access-mode oa_only。')

    skill_md = (adapter._skill_root / "SKILL.md").read_text(encoding="utf-8")
    ledger_md = (adapter._skill_root / "references/ledger-tools.md").read_text(encoding="utf-8")
    assert "public_output_root" in skill_md and "$PWD" in skill_md
    assert "META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT" in ledger_md and "$PWD" in ledger_md


# ---------------------------------------------------------------------------
# Group 2 & 3: RF-009 (Slim Reader template, defaults, dict flatten, dedup, all-errors, --dry-run)
# ---------------------------------------------------------------------------


def test_rf009_slim_reader_template_auto_fills_v41_and_passes_final_validation(tmp_path: Path) -> None:
    out, paper_id, job = _setup_one_paper_with_reader_job(tmp_path)
    template_reading = job["patch_template"]["reading"]
    assert set(template_reading) == {
        "status",
        "understanding_summary",
        "methods",
        "key_claims",
        "limitations",
        "credibility",
        "evidence_locators",
    }
    assert set(template_reading["credibility"]) == {
        "score",
        "assessment_confidence",
        "rationale",
        "strengths",
        "concerns",
    }
    assert "experimental_setup" not in template_reading
    assert "artifacts" not in template_reading
    assert "notes" not in template_reading
    assert "string[]" in job["instructions"] and "object[]" in job["instructions"]
    assert "--dry-run" in job["instructions"]

    # Slim patch omitting experimental_setup, artifacts, notes, and credibility strengths/concerns
    patch = {
        "schema_version": "deepfetch.reader.patch.v4",
        "assignment_id": job["assignment_id"],
        "paper_id": paper_id,
        "expected_fulltext_sha256": job["fulltext"]["sha256"],
        "status": "success",
        "reading": {
            "status": "complete",
            "understanding_summary": "Theoretical analysis without empirical setup.",
            "methods": ["Variational bound derivation"],
            "key_claims": [
                {
                    "claim": "Bound is tight under condition C.",
                    "evidence_locators": ["loc-1"],
                    "internal_support": "supported",
                    "support_rationale": "Theorem 1 proof in Section 3.",
                }
            ],
            "limitations": [
                {
                    "description": "Assumes Lipschitz continuity.",
                    "source": "authors",
                }
            ],
            "credibility": {
                "score": 4,
                "assessment_confidence": "medium",
                "rationale": "Proof steps are explicit and internally consistent.",
            },
            "evidence_locators": [
                {"id": "loc-1", "section": "3", "description": "Theorem 1 proof"}
            ],
        },
        "error": None,
    }
    patch_file = tmp_path / "slim-patch.json"
    patch_file.write_text(json.dumps(patch, ensure_ascii=False), encoding="utf-8")

    res = _run_papers("apply-reader", "--out-dir", str(out), "--result", str(patch_file))
    assert res.returncode == 0, res.stderr

    ledger = json.loads((out / "papers.json").read_text(encoding="utf-8"))
    stored = ledger["papers"][paper_id]["reading"]
    assert set(stored) == {
        "status",
        "understanding_summary",
        "methods",
        "experimental_setup",
        "key_claims",
        "limitations",
        "artifacts",
        "credibility",
        "evidence_locators",
        "notes",
    }
    assert stored["experimental_setup"] == {
        "datasets_samples": [],
        "protocols": [],
        "baselines_controls": [],
        "metrics": [],
        "hardware_software": [],
    }
    assert stored["artifacts"] == {
        k: {"reported": None, "items": []}
        for k in ("code", "data", "model", "project", "supplement")
    }
    assert stored["notes"] == []
    assert stored["credibility"]["strengths"] == []
    assert stored["credibility"]["concerns"] == []

    (out / "summary.md").write_text(f"# Synthesis\n\n[{paper_id}] proves Theorem 1.\n", encoding="utf-8")
    val = _run_papers("validate", "--out-dir", str(out), "--final", "--literature-access-mode", "oa_only")
    assert val.returncode == 0, val.stderr


def test_rf009_partial_optional_blocks_and_unknown_key_still_rejected(tmp_path: Path) -> None:
    out, paper_id, job = _setup_one_paper_with_reader_job(tmp_path)

    # Partial experimental_setup + partial artifacts succeed and auto-pad missing subkeys
    partial_patch = {
        "schema_version": "deepfetch.reader.patch.v4",
        "assignment_id": job["assignment_id"],
        "paper_id": paper_id,
        "expected_fulltext_sha256": job["fulltext"]["sha256"],
        "status": "success",
        "reading": {
            "status": "complete",
            "understanding_summary": "Empirical benchmark.",
            "experimental_setup": {"datasets_samples": ["CIFAR-10"]},
            "artifacts": {"code": {"reported": True, "items": [{"name": "repo", "url": "https://github.com/a/b"}]}},
            "credibility": {"score": 3, "assessment_confidence": "low", "rationale": "Single dataset only."},
        },
        "error": None,
    }
    p_file = tmp_path / "partial.json"
    p_file.write_text(json.dumps(partial_patch, ensure_ascii=False), encoding="utf-8")
    dry = _run_papers("apply-reader", "--out-dir", str(out), "--result", str(p_file), "--dry-run")
    assert dry.returncode == 0, dry.stderr
    assert json.loads(dry.stdout)["dry_run"] is True

    # Unknown extra key must still be rejected
    bad_extra = copy.deepcopy(partial_patch)
    bad_extra["reading"]["unexpected_field"] = "nope"
    bad_file = tmp_path / "extra.json"
    bad_file.write_text(json.dumps(bad_extra, ensure_ascii=False), encoding="utf-8")
    fail = _run_papers("apply-reader", "--out-dir", str(out), "--result", str(bad_file), "--dry-run")
    assert fail.returncode == 2
    assert "unexpected_field" in fail.stderr


def test_rf009_dict_flattening_locator_dedup_collect_all_errors_and_dry_run(tmp_path: Path) -> None:
    out, paper_id, job = _setup_one_paper_with_reader_job(tmp_path)
    before_ledger = (out / "papers.json").read_text(encoding="utf-8")
    before_state = (out / ".deepfetch/state.json").read_text(encoding="utf-8")

    # 1. Multi-error patch reports ALL errors in one shot + preserves strict locator_refs string check
    multi_bad = {
        "schema_version": "deepfetch.reader.patch.v4",
        "assignment_id": job["assignment_id"],
        "paper_id": paper_id,
        "expected_fulltext_sha256": "0" * 64,  # Error 1 (note: format valid, mismatch on apply; let's make format invalid)
        "status": "success",
        "reading": {
            "status": "complete",
            "understanding_summary": "   ",  # Error 2: empty
            "methods": ["Valid method"],
            "key_claims": [
                {
                    "claim": "Claim 1",
                    "evidence_locators": [{"id": "loc-1"}],  # Error 3: protocol ID field rejects dict
                    "internal_support": "supported",
                    "support_rationale": "Sec 2",
                },
                {
                    "claim": "Claim 2",
                    "evidence_locators": ["loc-missing"],  # Error 4: unknown locator ref
                    "internal_support": "supported",
                    "support_rationale": "Sec 3",
                },
            ],
            "credibility": {
                "score": 4,
                "assessment_confidence": None,  # Error 5: score without confidence
                "rationale": "",  # Error 6: empty rationale
            },
            "evidence_locators": [
                {"id": "loc-1", "page": 1, "description": "First"},
                {"id": "loc-1", "page": 2, "description": "Conflicting"},  # Error 7: conflicting duplicate
            ],
        },
        "error": None,
    }
    multi_bad["expected_fulltext_sha256"] = "not-a-sha"  # Error 1: invalid sha format
    bad_file = tmp_path / "multi-bad.json"
    bad_file.write_text(json.dumps(multi_bad, ensure_ascii=False), encoding="utf-8")

    res_bad = _run_papers("apply-reader", "--out-dir", str(out), "--result", str(bad_file), "--dry-run")
    assert res_bad.returncode == 2
    err = res_bad.stderr
    assert "expected_fulltext_sha256" in err
    assert "understanding_summary" in err
    assert "loc-missing" in err
    assert "assessment_confidence" in err
    assert "credibility.rationale" in err
    assert "loc-1" in err
    # Ensure dry-run left disk untouched
    assert (out / "papers.json").read_text(encoding="utf-8") == before_ledger
    assert (out / ".deepfetch/state.json").read_text(encoding="utf-8") == before_state

    # 2. Lossless dict flattening + identical locator dedup + dry-run non-mutation + real apply
    coercible = {
        "schema_version": "deepfetch.reader.patch.v4",
        "assignment_id": job["assignment_id"],
        "paper_id": paper_id,
        "expected_fulltext_sha256": job["fulltext"]["sha256"],
        "status": "success",
        "reading": {
            "status": "complete",
            "understanding_summary": "Coercible patch test.",
            "methods": [
                {"name": "Integrated Gradients", "description": "Path integral attribution"},
                {"title": "Ablation", "detail": "6 baselines"},
            ],
            "experimental_setup": {
                "metrics": [{"name": "AUROC", "value": "0.94"}],
            },
            "key_claims": [
                {
                    "claim": "IG achieves 0.94 AUROC.",
                    "evidence_locators": ["loc-1"],
                    "internal_support": "supported",
                    "support_rationale": "Table 1",
                }
            ],
            "limitations": [],
            "credibility": {
                "score": 4,
                "assessment_confidence": "high",
                "rationale": "Clear empirical validation.",
                "strengths": [{"name": "Baselines", "detail": "Comprehensive comparison"}],
                "concerns": [{"title": "Seed count", "summary": "Only 3 seeds reported"}],
            },
            "evidence_locators": [
                {"id": "loc-1", "page": 4, "section": "4", "element": "Table 1", "description": "AUROC results"},
                {"id": "loc-1", "page": 4, "section": "4", "element": "Table 1", "description": "AUROC results"},
            ],
            "notes": [{"key": "note-1", "text": "Reproducible setup"}],
        },
        "error": None,
    }
    good_file = tmp_path / "coercible.json"
    good_file.write_text(json.dumps(coercible, ensure_ascii=False), encoding="utf-8")

    dry_ok = _run_papers("apply-reader", "--out-dir", str(out), "--result", str(good_file), "--dry-run")
    assert dry_ok.returncode == 0, dry_ok.stderr
    assert json.loads(dry_ok.stdout)["valid"] is True
    assert json.loads(dry_ok.stdout)["dry_run"] is True
    assert (out / "papers.json").read_text(encoding="utf-8") == before_ledger
    assert (out / ".deepfetch/state.json").read_text(encoding="utf-8") == before_state

    real_ok = _run_papers("apply-reader", "--out-dir", str(out), "--result", str(good_file))
    assert real_ok.returncode == 0, real_ok.stderr
    reading = json.loads((out / "papers.json").read_text(encoding="utf-8"))["papers"][paper_id]["reading"]
    assert reading["methods"] == [
        "Integrated Gradients：Path integral attribution",
        "Ablation：6 baselines",
    ]
    assert reading["experimental_setup"]["metrics"] == ["AUROC：0.94"]
    assert reading["credibility"]["strengths"] == ["Baselines：Comprehensive comparison"]
    assert reading["credibility"]["concerns"] == ["Seed count：Only 3 seeds reported"]
    assert reading["notes"] == ["note-1：Reproducible setup"]
    assert len(reading["evidence_locators"]) == 1


# ---------------------------------------------------------------------------
# Group 4: RF-009 (Eager abstract_supported validation in upsert)
# ---------------------------------------------------------------------------


def test_rf009_upsert_rejects_abstract_supported_without_abstract_immediately(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert _run_papers("init", "--out-dir", str(out), "--topic", "Abstract check").returncode == 0

    # 1. Direct abstract_supported with null abstract fails immediately without touching papers.json
    bad_intake = tmp_path / "bad.json"
    bad_intake.write_text(
        json.dumps(
            {
                "title": "No Abstract Paper",
                "doi": "10.1000/noabs",
                "pre_understanding": {
                    "summary": "Claims abstract support without abstract.",
                    "evidence_level": "abstract_supported",
                    "basis": [{"type": "abstract", "source": "https://example.org", "locator": None}],
                    "why_included": "Test",
                    "uncertainty": None,
                },
            }
        ),
        encoding="utf-8",
    )
    res_bad = _run_papers("upsert", "--out-dir", str(out), "--input", str(bad_intake))
    assert res_bad.returncode == 2
    assert "abstract" in res_bad.stderr.lower()
    assert json.loads((out / "papers.json").read_text(encoding="utf-8"))["paper_order"] == []

    # 2. Insert with title_only + abstract=None, then try upgrading to abstract_supported without abstract -> rejected
    title_only_in = tmp_path / "title_only.json"
    title_only_in.write_text(
        json.dumps({"title": "Upgradeable Paper", "doi": "10.1000/upgrade", "evidence_level": "title_only"}),
        encoding="utf-8",
    )
    res_t = _run_papers("upsert", "--out-dir", str(out), "--input", str(title_only_in))
    assert res_t.returncode == 0
    pid = json.loads(res_t.stdout)["upserted"][0]

    upgrade_no_abs = tmp_path / "up_no_abs.json"
    upgrade_no_abs.write_text(
        json.dumps({"paper_id": pid, "title": "Upgradeable Paper", "evidence_level": "abstract_supported"}),
        encoding="utf-8",
    )
    res_up_bad = _run_papers("upsert", "--out-dir", str(out), "--input", str(upgrade_no_abs))
    assert res_up_bad.returncode == 2
    assert json.loads((out / "papers.json").read_text(encoding="utf-8"))["papers"][pid]["pre_understanding"]["evidence_level"] == "title_only"

    # 3. Insert with title_only + non-empty abstract, then upgrade to abstract_supported without resending abstract -> succeeds
    with_abs_in = tmp_path / "with_abs.json"
    with_abs_in.write_text(
        json.dumps(
            {
                "title": "Already Has Abstract",
                "doi": "10.1000/hasabs",
                "abstract": "Real abstract text.",
                "evidence_level": "title_only",
            }
        ),
        encoding="utf-8",
    )
    res_a = _run_papers("upsert", "--out-dir", str(out), "--input", str(with_abs_in))
    assert res_a.returncode == 0
    pid2 = json.loads(res_a.stdout)["upserted"][0]

    upgrade_ok = tmp_path / "up_ok.json"
    upgrade_ok.write_text(
        json.dumps({"paper_id": pid2, "title": "Already Has Abstract", "evidence_level": "abstract_supported"}),
        encoding="utf-8",
    )
    res_up_ok = _run_papers("upsert", "--out-dir", str(out), "--input", str(upgrade_ok))
    assert res_up_ok.returncode == 0, res_up_ok.stderr
    assert json.loads((out / "papers.json").read_text(encoding="utf-8"))["papers"][pid2]["pre_understanding"]["evidence_level"] == "abstract_supported"


# ---------------------------------------------------------------------------
# Group 5: RF-008 (DeepFetch high effort, Acquisition medium, others ultra, anti-overdefense prompts)
# ---------------------------------------------------------------------------


def test_rf008_deepfetch_uses_high_effort_while_acquisition_and_stages_stay_isolated(tmp_path: Path) -> None:
    assert codex_runtime.CODEX_DEEPFETCH_REASONING_EFFORT == "high"
    assert codex_runtime.CODEX_DEEPFETCH_REASONING_EFFORT_CONFIG == 'model_reasoning_effort="high"'
    assert codex_runtime.CODEX_ACQUISITION_REASONING_EFFORT == "medium"

    # Non-durable DeepFetch argv
    runner = RecordingRunner(PROTOTYPE_EMPTY_FINAL)
    df_adapter = CodexDeepFetchAdapter(tmp_path / "df", process_runner=runner)
    req = replace(_request(), runtime_binding=df_adapter.runtime_binding(), job_ref=None)
    df_adapter.execute(req)
    argv_nd = runner.calls[0][0]
    assert 'model_reasoning_effort="high"' in argv_nd
    assert 'model_reasoning_effort="ultra"' not in argv_nd

    # Durable DeepFetch argv
    df_durable_argv = df_adapter._durable_argv(
        job_ref="job-df-high",
        runtime_binding_hash="a" * 64,
        schema_path=tmp_path / "s.json",
        result_path=tmp_path / "r.json",
        native_session_ref=None,
    )
    assert 'model_reasoning_effort="high"' in df_durable_argv
    assert 'model_reasoning_effort="ultra"' not in df_durable_argv

    # Acquisition stays medium
    acq_runner = _AcqSequenceRunner(
        [{"results": [{"paper_id": "p1", "status": "missing", "path": None, "format": None, "failure": {"code": "oa_not_found", "detail": "none"}}]}]
    )
    acq_adapter = CodexAcquisitionRootAdapter(
        tmp_path / "acq",
        _AcquisitionDelegate(),
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=acq_runner,
    )
    acq_adapter.acquire(_batch_request(tmp_path, (AcquisitionPaper("p1", "Title", None, None, ()),)))
    assert [x for x in acq_runner.argvs[0] if x.startswith("model_reasoning_effort=")] == [
        'model_reasoning_effort="medium"'
    ]

    # Target/Stages use adaptive maximum effort (safe offline fallback: high); shared profile digest unchanged
    harness_runner = _RecordedRunner(
        "codex",
        ({"type": "thread.started", "thread_id": "t-target"}, {"type": "turn.completed"}),
    )
    CodexHarnessAdapter(tmp_path / "harness", runner=harness_runner).invoke(_invocation("codex"))
    assert codex_runtime.codex_root_reasoning_preset_config(codex_runtime.CODEX_MODEL_REF) in harness_runner.calls[-1][0]
    assert root_capability_profile("deepfetch").digest == root_capability_profile("idea").digest


def test_rf008_system_prompts_warn_against_over_defensiveness_and_prefer_local_scripts() -> None:
    assert "不要过度防御" in RESEARCH_SYSTEM_PROMPT
    assert "空转" in RESEARCH_SYSTEM_PROMPT

    assert "Cycle" not in DEEPFETCH_SYSTEM_PROMPT
    assert "不要过度防御" in DEEPFETCH_SYSTEM_PROMPT
    assert "空转" in DEEPFETCH_SYSTEM_PROMPT
    assert "scripts/openalex.py" in DEEPFETCH_SYSTEM_PROMPT
    assert "scripts/arxiv.py" in DEEPFETCH_SYSTEM_PROMPT
    assert "web_search" in DEEPFETCH_SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# Group 6: RF-008 (Neutral OpenAlex non-zero activity label)
# ---------------------------------------------------------------------------


def test_rf008_openalex_failure_label_is_neutral_and_allowlisted(tmp_path: Path) -> None:
    from test_deepfetch_activity_freshness_and_labels import _setup_segment
    from meta_research.deepfetch import validate_deepfetch_activity_events

    adapter, job_ref, binding_hash, segment = _setup_segment(tmp_path)
    event = {
        "type": "item.completed",
        "item": {
            "id": "cmd-oa-fail",
            "type": "command_execution",
            "command": "python3 openalex.py --help",
            "status": "failed",
        },
    }
    (segment / "stdout.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
    events = adapter.recent_activity_events(job_ref, binding_hash)
    assert len(events) == 1
    assert events[0]["label"] == "OpenAlex 命令未成功，正在调整检索方式"
    assert "受限" not in str(events[0]["label"])
    assert validate_deepfetch_activity_events(events) == events
