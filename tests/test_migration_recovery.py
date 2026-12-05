from __future__ import annotations

from migration_support import schema_head

import hashlib
import json
import sqlite3
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from sqlalchemy import URL, create_engine, event

from meta_research.migration import (
    _begin_migration_transaction,
    _configure_migration_sqlite,
    upgrade_database,
)
from meta_research.composition import build_production_runtime
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.paths import prepare_data_root


LEGACY_QUESTION = {
    "title": "保留的 legacy Proposal",
    "unknown_statement": "旧问题仍需重新绑定到 v2 draft。",
    "answer_shape": "形成可核验结论。",
    "applicability_scope": "legacy migration",
    "background_context": "升级前已生成。",
    "requirements_constraints": "不得静默变成 current。",
}


def _upgrade_to_revision(database: Path, revision: str) -> None:
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(database)), future=True
    )
    event.listen(engine, "connect", _configure_migration_sqlite)
    event.listen(engine, "begin", _begin_migration_transaction)
    config = Config()
    config.set_main_option("script_location", str(files("meta_research.migrations")))
    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, revision)
    finally:
        engine.dispose()


def _downgrade_to_revision(database: Path, revision: str) -> None:
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(database)), future=True
    )
    event.listen(engine, "connect", _configure_migration_sqlite)
    event.listen(engine, "begin", _begin_migration_transaction)
    config = Config()
    config.set_main_option("script_location", str(files("meta_research.migrations")))
    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, revision)
    finally:
        engine.dispose()


def test_0021_source_only_bundle_report_upgrades_but_cannot_advance(
    tmp_path: Path,
) -> None:
    """0021 history survives 0022 without inventing the projection receipt."""

    from meta_research.owners.common import AcceptanceReceipt
    from test_public_bundle_stage import (
        _bundle_runtime,
        _prepare_bundle_request,
    )

    legacy_db = tmp_path / "source-only-bundle-report-0021.sqlite3"
    _upgrade_to_revision(legacy_db, "0021_bundle_report_closure")
    empty_refs_json = canonical_json([])
    empty_refs_hash = canonical_hash([])
    legacy_report_json = canonical_json({})
    legacy_report_hash = canonical_hash({})
    source_receipt_hash = canonical_hash({"legacy": "source-receipt"})
    graph_receipt_hash = canonical_hash({"legacy": "graph-receipt"})
    report_receipt_hash = canonical_hash({"legacy": "report-receipt"})
    with sqlite3.connect(legacy_db) as connection:
        # Foreign-key enforcement is intentionally disabled on the 0021 -> 0022
        # migration fixture.  That historical row is verified after 0022 and
        # rebound to a real current Bundle Run before exercising the public
        # Owner APIs below.
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "INSERT INTO ar_bundle_reports ("
            "report_ref, run_ref, ordinal, request_ref, attempt_ref, fence_ref, "
            "formal_plan_ref, plan_document_hash, "
            "formal_plan_content_receipt_ref, "
            "formal_plan_content_receipt_hash, target_graph_ref, "
            "target_graph_generation, target_set_hash, coverage_hash, "
            "target_graph_receipt_ref, target_graph_receipt_hash, "
            "target_refs_json, target_refs_hash, notice_refs_json, "
            "notice_refs_hash, handoff_manifest_refs_json, "
            "handoff_manifest_refs_hash, target_commit_receipts_json, "
            "target_commit_receipts_hash, report_json, report_hash, "
            "disposition, idempotency_key, request_hash, receipt_ref, "
            "receipt_hash, accepted_at) VALUES ("
            ":report_ref, :run_ref, 1, :request_ref, :attempt_ref, :fence_ref, "
            ":formal_plan_ref, :plan_document_hash, :source_receipt_ref, "
            ":source_receipt_hash, :target_graph_ref, 0, :target_set_hash, "
            ":coverage_hash, :graph_receipt_ref, :graph_receipt_hash, "
            ":empty_refs_json, :empty_refs_hash, :empty_refs_json, "
            ":empty_refs_hash, :empty_refs_json, :empty_refs_hash, "
            ":empty_refs_json, :empty_refs_hash, :report_json, :report_hash, "
            "'realized', :idempotency_key, :request_hash, :receipt_ref, "
            ":receipt_hash, 21.0)",
            {
                "report_ref": "bundle_report_source_only_0021",
                "run_ref": "bundle_run_source_only_0021",
                "request_ref": "bundle_request_source_only_0021",
                "attempt_ref": "bundle_attempt_source_only_0021",
                "fence_ref": "bundle_fence_source_only_0021",
                "formal_plan_ref": "formal_plan_source_only_0021",
                "plan_document_hash": canonical_hash(
                    {"legacy": "plan-document"}
                ),
                "source_receipt_ref": "formal_plan_source_receipt_0021",
                "source_receipt_hash": source_receipt_hash,
                "target_graph_ref": "target_graph_source_only_0021",
                "target_set_hash": canonical_hash({"legacy": "target-set"}),
                "coverage_hash": canonical_hash({"legacy": "coverage"}),
                "graph_receipt_ref": "target_graph_receipt_0021",
                "graph_receipt_hash": graph_receipt_hash,
                "empty_refs_json": empty_refs_json,
                "empty_refs_hash": empty_refs_hash,
                "report_json": legacy_report_json,
                "report_hash": legacy_report_hash,
                "idempotency_key": "legacy-source-only-report-0021",
                "request_hash": canonical_hash({"legacy": "request"}),
                "receipt_ref": "bundle_report_receipt_source_only_0021",
                "receipt_hash": report_receipt_hash,
            },
        )
        connection.commit()

    _upgrade_to_revision(legacy_db, "0022_target_run_runtime")
    with sqlite3.connect(legacy_db) as connection:
        migrated = connection.execute(
            "SELECT formal_plan_projection_digest, "
            "formal_plan_projection_receipt_ref, "
            "formal_plan_projection_receipt_hash, completion_contract_hash, "
            "formal_plan_briefs_hash FROM ar_bundle_reports WHERE "
            "report_ref = 'bundle_report_source_only_0021'"
        ).fetchone()
        migrated_row = dict(
            zip(
                (col[1] for col in connection.execute("PRAGMA table_info(ar_bundle_reports)")),
                connection.execute(
                    "SELECT * FROM ar_bundle_reports WHERE "
                    "report_ref = 'bundle_report_source_only_0021'"
                ).fetchone(),
                strict=True,
            )
        )
    assert migrated == (None, None, None, None, None)

    data_root = prepare_data_root(tmp_path / "source-only-bundle-report")
    _upgrade_to_revision(data_root.database, "0021_bundle_report_closure")
    _upgrade_to_revision(data_root.database, "0022_target_run_runtime")
    upgrade_database(data_root.database)
    with sqlite3.connect(data_root.database) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    runtime = _bundle_runtime(data_root.root)
    try:
        _prepare_bundle_request(runtime)
        assert runtime.bundle_stage.process_once()
        current = runtime.bundle_stage.query_current()
        request_value = current["stage_run_request"]
        assert isinstance(request_value, dict)
        request = runtime.owners.advancement_engine.query_bundle_stage_request(
            request_value["cycle_ref"]
        )
        assert request is not None
        run = runtime.owners.agent_runtime.query_bundle_stage_run(
            request.request_ref
        )
        assert run is not None
        rebound = {
            **migrated_row,
            "run_ref": run.run_ref,
            "request_ref": request.request_ref,
            "attempt_ref": run.attempt_ref,
            "fence_ref": run.fence_ref,
        }
        with sqlite3.connect(data_root.database) as connection:
            connection.execute("PRAGMA foreign_keys=OFF")
            cols = list(rebound)
            connection.execute(
                f"INSERT INTO ar_bundle_reports ({','.join(cols)}) "
                f"VALUES ({','.join(':' + col for col in cols)})",
                rebound,
            )
            before = connection.execute(
                "SELECT completed_run_count FROM agent_runtime_state WHERE "
                "singleton = 'owner'"
            ).fetchone()
            commit_count_before = connection.execute(
                "SELECT count(*) FROM ae_stage_commits"
            ).fetchone()
            connection.commit()
        assert before is not None and commit_count_before is not None

        legacy_receipt = AcceptanceReceipt(
            issuer="agent_runtime",
            kind="bundle_report_accepted",
            receipt_ref="bundle_report_receipt_source_only_0021",
            subject_ref="bundle_report_source_only_0021",
            payload_hash=report_receipt_hash,
        )
        with pytest.raises(
            OwnerConflict,
            match="bundle_report_formal_plan_projection_required",
        ):
            runtime.owners.agent_runtime.query_bundle_report(
                "bundle_report_source_only_0021"
            )
        with pytest.raises(
            OwnerConflict,
            match="bundle_report_formal_plan_projection_required",
        ):
            runtime.owners.agent_runtime.complete_bundle_run(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                report_ref="bundle_report_source_only_0021",
                decision_receipt=legacy_receipt,
                idempotency_key="reject-source-only-report-completion",
            )
        with pytest.raises(
            OwnerConflict,
            match="bundle_report_formal_plan_projection_required",
        ):
            runtime.owners.advancement_engine.commit_bundle_stage(
                request_ref=request.request_ref,
                run_ref=run.run_ref,
                bundle_report_ref="bundle_report_source_only_0021",
                run_completion_receipt=AcceptanceReceipt(
                    issuer="agent_runtime",
                    kind="stage_run_completed",
                    receipt_ref="unreachable-completion-receipt",
                    subject_ref=run.run_ref,
                    payload_hash="0" * 64,
                ),
                bundle_report_receipt=legacy_receipt,
                idempotency_key="reject-source-only-report-stage-commit",
            )

        with sqlite3.connect(data_root.database) as connection:
            completed_after = connection.execute(
                "SELECT completed_run_count FROM agent_runtime_state WHERE "
                "singleton = 'owner'"
            ).fetchone()
            commit_count_after = connection.execute(
                "SELECT count(*) FROM ae_stage_commits"
            ).fetchone()
        assert completed_after == before
        assert commit_count_after == commit_count_before
        assert runtime.owners.agent_runtime.query_bundle_run_completion(
            run.run_ref
        ) is None
        assert runtime.owners.advancement_engine.query_bundle_stage_commit(
            request.request_ref
        ) is None
    finally:
        runtime.close()


def _insert_completed_0008_quest(
    connection: sqlite3.Connection,
) -> dict[str, str]:
    """Freeze a valid v1 confirmation/Quest chain as it existed at 0008."""

    initialization_id = "quest_init_pre_0009_completed"
    proposal_ref = "question_proposal_pre_0009"
    preview_ref = "hc_preview_pre_0009"
    confirmation_ref = "hc_confirmation_pre_0009"
    quest_ref = "quest_pre_0009"
    quest_receipt_ref = "rg_quest_receipt_pre_0009"
    draft = {
        "goal": "Preserve the accepted pre-0009 Quest.",
        "completion_criteria": "Recover its missing broad authorization.",
        "key_configuration": "local and reversible research only",
        "literature_scope": "open_access",
        "initial_question_direction": "Use the already accepted question.",
        "material_receipts": [],
    }
    draft_hash = canonical_hash(draft)
    proposal = dict(LEGACY_QUESTION)
    proposal_hash = canonical_hash(proposal)

    def target(assertion: dict[str, object]) -> dict[str, object]:
        return {**assertion, "target_hash": canonical_hash(assertion)}

    assertions = [
        target(
            {
                "owner": "research_graph",
                "operation": "accept_quest",
                "may_change": ["quest_identity", "goal_revision", "graph_head"],
                "will_not_change": ["question_identity", "research_cycle"],
                "preconditions": [
                    "exact_human_confirmation",
                    "no_existing_quest_for_initialization",
                ],
                "risks": ["quest_may_remain_empty_if_downstream_acceptance_fails"],
                "stale_if": [
                    "quest_draft_revision_changes",
                    "proposal_changes",
                ],
                "bindings": {
                    "initialization_id": initialization_id,
                    "draft_revision": 1,
                    "draft_hash": draft_hash,
                    "proposal_ref": proposal_ref,
                    "proposal_hash": proposal_hash,
                },
            }
        ),
        target(
            {
                "owner": "research_memory",
                "operation": "accept_question_content",
                "may_change": [
                    "immutable_question_content",
                    "managed_custody",
                ],
                "will_not_change": [
                    "question_identity",
                    "quest_graph",
                    "research_cycle",
                ],
                "preconditions": [
                    "exact_human_confirmation",
                    "exact_quest_receipt",
                ],
                "risks": ["custody_failure_leaves_the_accepted_quest_empty"],
                "stale_if": ["proposal_changes", "quest_receipt_changes"],
                "bindings": {
                    "initialization_id": initialization_id,
                    "proposal_ref": proposal_ref,
                    "proposal_hash": proposal_hash,
                },
            }
        ),
        target(
            {
                "owner": "research_graph",
                "operation": "accept_root_question",
                "may_change": [
                    "root_question_identity",
                    "quest_question_edge",
                ],
                "will_not_change": ["question_content", "research_cycle"],
                "preconditions": [
                    "exact_quest_receipt",
                    "exact_rm_content_receipt",
                ],
                "risks": [
                    "question_identity_is_not_created_if_either_receipt_is_stale"
                ],
                "stale_if": [
                    "quest_receipt_changes",
                    "content_receipt_changes",
                ],
                "bindings": {
                    "initialization_id": initialization_id,
                    "proposal_ref": proposal_ref,
                    "proposal_hash": proposal_hash,
                },
            }
        ),
        target(
            {
                "owner": "advancement_engine",
                "operation": "activate_initial_cycle",
                "may_change": ["research_cycle", "foreground_cycle"],
                "will_not_change": [
                    "quest_goal",
                    "question_content",
                    "question_identity",
                ],
                "preconditions": [
                    "exact_quest_receipt",
                    "exact_root_question_receipt",
                ],
                "risks": ["cycle_remains_not_attempted_if_question_receipt_is_stale"],
                "stale_if": [
                    "quest_receipt_changes",
                    "root_question_receipt_changes",
                ],
                "bindings": {
                    "initialization_id": initialization_id,
                    "proposal_ref": proposal_ref,
                    "proposal_hash": proposal_hash,
                },
            }
        ),
    ]
    assertions_hash = canonical_hash(assertions)
    preview_request = {
        "initialization_id": initialization_id,
        "quest_draft_revision": 1,
        "quest_draft_hash": draft_hash,
        "proposal_ref": proposal_ref,
        "proposal_hash": proposal_hash,
    }
    preview_hash = canonical_hash(
        {
            "schema_ref": "meta-research/quest-initialization-impact-preview/v1",
            **preview_request,
            "assertions_hash": assertions_hash,
        }
    )
    confirmation_request = {
        **preview_request,
        "preview_ref": preview_ref,
        "preview_hash": preview_hash,
    }
    confirmation_hash = canonical_hash(
        {
            "schema_ref": "meta-research/owner-acceptance-receipt/v1",
            "issuer": "human_collaboration",
            "kind": "quest_bundle_confirmation",
            "subject_ref": initialization_id,
            "bindings": confirmation_request,
        }
    )
    quest_bindings = {
        "initialization_id": initialization_id,
        "draft_revision": 1,
        "draft_hash": draft_hash,
        "proposal_ref": proposal_ref,
        "proposal_hash": proposal_hash,
        "preview_ref": preview_ref,
        "preview_hash": preview_hash,
        "confirmation_ref": confirmation_ref,
        "confirmation_hash": confirmation_hash,
    }
    quest_receipt_hash = canonical_hash(
        {
            "schema_ref": "meta-research/owner-acceptance-receipt/v1",
            "issuer": "research_graph",
            "kind": "quest_acceptance",
            "subject_ref": quest_ref,
            "bindings": quest_bindings,
        }
    )
    values = {
        **quest_bindings,
        "quest_ref": quest_ref,
        "quest_receipt_ref": quest_receipt_ref,
        "quest_receipt_hash": quest_receipt_hash,
        "draft_json": canonical_json(draft),
        "proposal_json": canonical_json(proposal),
        "preview_json": canonical_json(assertions),
        "assertions_hash": assertions_hash,
    }
    connection.execute(
        "INSERT INTO hc_quest_initializations "
        "(initialization_id, status, draft_revision, draft_json, draft_hash, "
        "proposal_revision, proposal_ref, proposal_json, proposal_hash, "
        "proposal_basis_revision, proposal_basis_hash, preview_ref, preview_hash, "
        "preview_json, preview_basis_revision, preview_basis_hash, "
        "preview_proposal_ref, preview_proposal_hash, confirmation_ref, "
        "confirmation_hash, confirmed_draft_revision, confirmed_draft_hash, "
        "confirmed_proposal_ref, confirmed_proposal_hash, confirmed_preview_ref, "
        "confirmed_preview_hash, created_at, updated_at, draft_schema_ref) VALUES "
        "(:initialization_id, 'completed', 1, :draft_json, :draft_hash, 1, "
        ":proposal_ref, :proposal_json, :proposal_hash, 1, :draft_hash, "
        ":preview_ref, :preview_hash, :preview_json, 1, :draft_hash, "
        ":proposal_ref, :proposal_hash, :confirmation_ref, :confirmation_hash, "
        "1, :draft_hash, :proposal_ref, :proposal_hash, :preview_ref, "
        ":preview_hash, 100.0, 101.0, "
        "'meta-research/quest-initialization-draft/v1')",
        values,
    )
    connection.execute(
        "INSERT INTO hc_quest_draft_revisions "
        "(initialization_id, revision, draft_json, draft_hash, recorded_at, "
        "draft_schema_ref) VALUES (:initialization_id, 1, :draft_json, "
        ":draft_hash, 100.0, 'meta-research/quest-initialization-draft/v1')",
        values,
    )
    connection.execute(
        "INSERT INTO hc_question_proposals "
        "(proposal_ref, initialization_id, revision, basis_revision, basis_hash, "
        "content_json, proposal_hash, recorded_at, schema_ref) VALUES "
        "(:proposal_ref, :initialization_id, 1, 1, :draft_hash, :proposal_json, "
        ":proposal_hash, 100.0, 'meta-research/question-proposal/v1')",
        values,
    )
    connection.execute(
        "INSERT INTO hc_confirmation_previews "
        "(preview_ref, initialization_id, basis_revision, basis_hash, "
        "proposal_ref, proposal_hash, assertions_json, assertions_hash, "
        "preview_hash, recorded_at) VALUES (:preview_ref, :initialization_id, 1, "
        ":draft_hash, :proposal_ref, :proposal_hash, :preview_json, "
        ":assertions_hash, :preview_hash, 100.0)",
        values,
    )
    connection.execute(
        "INSERT INTO hc_reconciliation_checkpoints "
        "(initialization_id, state, first_missing_step, attempt_count, "
        "reason_code, next_retry_at, updated_at) VALUES "
        "(:initialization_id, 'completed', NULL, 3, NULL, NULL, 101.0)",
        values,
    )
    connection.execute(
        "INSERT INTO rg_quests "
        "(quest_ref, initialization_id, draft_revision, draft_hash, proposal_ref, "
        "proposal_hash, preview_ref, preview_hash, goal_json, confirmation_ref, "
        "confirmation_hash, receipt_ref, receipt_hash, accepted_at) VALUES "
        "(:quest_ref, :initialization_id, 1, :draft_hash, :proposal_ref, "
        ":proposal_hash, :preview_ref, :preview_hash, :draft_json, "
        ":confirmation_ref, :confirmation_hash, :quest_receipt_ref, "
        ":quest_receipt_hash, 101.0)",
        values,
    )
    connection.execute(
        "UPDATE research_graph_state SET revision = revision + 1, "
        "quest_count = quest_count + 1 WHERE singleton = 'owner'"
    )
    return {
        "initialization_id": initialization_id,
        "preview_ref": preview_ref,
        "preview_hash": preview_hash,
        "confirmation_ref": confirmation_ref,
        "confirmation_hash": confirmation_hash,
        "quest_ref": quest_ref,
        "quest_receipt_ref": quest_receipt_ref,
        "quest_receipt_hash": quest_receipt_hash,
    }


@pytest.mark.parametrize(
    ("legacy_draft", "with_proposal"),
    [
        (
            {
                "goal": "迁移合法 v1 Quest",
                "completion_criteria": "打开后得到 v2",
                "key_configuration": "保留关键配置",
                "literature_scope": "open_access",
                "initial_question_direction": "保留初始方向",
                "material_receipts": [],
            },
            True,
        ),
        (
            {
                "goal": "迁移另一个合法 v1 Quest",
                "completion_criteria": "无 Proposal 时仍完整保留旧草案",
                "key_configuration": "保留第二份关键配置",
                "literature_scope": "comprehensive",
                "initial_question_direction": "保留第二份初始方向",
                "material_receipts": [],
            },
            False,
        ),
    ],
    ids=("valid-v1-with-proposal", "valid-v1-without-proposal"),
)
def test_active_legacy_v1_is_upgraded_before_runtime_open_resume(
    tmp_path: Path,
    legacy_draft: dict[str, object],
    with_proposal: bool,
) -> None:
    data_root = prepare_data_root(tmp_path / "legacy-open")
    _upgrade_to_revision(data_root.database, "0002_quest_initialization")
    draft_json = json.dumps(
        legacy_draft, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    draft_hash = canonical_hash(legacy_draft)
    proposal_json = json.dumps(
        LEGACY_QUESTION, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    proposal_hash = canonical_hash(LEGACY_QUESTION)
    with sqlite3.connect(data_root.database) as connection:
        connection.execute(
            "INSERT INTO hc_quest_initializations "
            "(initialization_id, status, draft_revision, draft_json, draft_hash, "
            "proposal_revision, proposal_ref, proposal_json, proposal_hash, "
            "proposal_basis_revision, proposal_basis_hash, created_at, updated_at) "
            "VALUES ('quest_init_legacy_open', ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, 19.0, 19.0)",
            (
                "proposal_ready" if with_proposal else "draft",
                draft_json,
                draft_hash,
                1 if with_proposal else 0,
                "question_proposal_legacy" if with_proposal else None,
                proposal_json if with_proposal else None,
                proposal_hash if with_proposal else None,
                1 if with_proposal else None,
                draft_hash if with_proposal else None,
            ),
        )
        connection.execute(
            "INSERT INTO hc_quest_draft_revisions "
            "(initialization_id, revision, draft_json, draft_hash, recorded_at) "
            "VALUES ('quest_init_legacy_open', 1, ?, ?, 19.0)",
            (draft_json, draft_hash),
        )
        if with_proposal:
            connection.execute(
                "INSERT INTO hc_question_proposals "
                "(proposal_ref, initialization_id, revision, basis_revision, "
                "basis_hash, content_json, proposal_hash, recorded_at) VALUES "
                "('question_proposal_legacy', 'quest_init_legacy_open', 1, 1, "
                "?, ?, ?, 19.0)",
                (draft_hash, proposal_json, proposal_hash),
            )
        connection.commit()

    runtime = build_production_runtime(data_root)
    try:
        current = runtime.owners.human_collaboration.query_current_quest_creation()
        assert current is not None
        assert current["quest_draft"]["schema_ref"] == (
            "meta-research/quest-initialization-draft/v2"
        )
        assert current["quest_draft"]["revision"] == 2
        upgraded = current["quest_draft"]["value"]
        assert set(upgraded) == {
            "goal",
            "completion_criteria",
            "time_budget",
            "route",
            "resource_envelope_ref",
            "resource_envelope_hash",
            "literature",
            "background_and_initial_direction",
            "research_style",
        }
        assert upgraded["research_style"] == "balanced"
        assert upgraded["goal"] == legacy_draft["goal"]
        assert upgraded["completion_criteria"] == legacy_draft.get(
            "completion_criteria", ""
        )
        assert upgraded["time_budget"] == "open"
        assert upgraded["route"] == "direct"
        assert upgraded["resource_envelope_ref"] is None
        assert upgraded["resource_envelope_hash"] is None
        assert upgraded["literature"]["mode"] == (
            "oa_only"
            if legacy_draft.get("literature_scope") == "open_access"
            else "oa_then_institution"
        )
        if with_proposal:
            assert "保留关键配置" in upgraded["background_and_initial_direction"]
            assert "保留初始方向" in upgraded["background_and_initial_direction"]
        assert current["intent_session"]["status"] == "open"
        if with_proposal:
            assert current["status"] == "proposal_stale"
            assert current["proposal"]["status"] == "stale"

        resumed = runtime.owners.human_collaboration.create_quest(
            {}, "legacy-open-resume"
        )
        assert resumed["initialization_id"] == "quest_init_legacy_open"
        assert resumed["quest_draft"] == current["quest_draft"]
    finally:
        runtime.close()

    with sqlite3.connect(data_root.database) as connection:
        revisions = connection.execute(
            "SELECT revision, draft_json, draft_hash, draft_schema_ref FROM "
            "hc_quest_draft_revisions WHERE initialization_id = "
            "'quest_init_legacy_open' ORDER BY revision"
        ).fetchall()
        pending_intent_count = connection.execute(
            "SELECT pending_intent_count FROM human_collaboration_state "
            "WHERE singleton = 'owner'"
        ).fetchone()
    assert revisions[0] == (
        1,
        draft_json,
        draft_hash,
        "meta-research/quest-initialization-draft/v1",
    )
    assert revisions[1][0] == 2
    assert revisions[1][3] == "meta-research/quest-initialization-draft/v2"
    assert pending_intent_count == (1,)


@pytest.mark.parametrize(
    "corruption",
    (
        "invalid-initialization-json",
        "initialization-hash-mismatch",
        "missing-revision-row",
        "revision-schema-mismatch",
        "revision-value-mismatch",
        "semantic-empty-object",
        "semantic-arbitrary-object",
        "semantic-missing-field",
        "semantic-invalid-field-type",
        "semantic-empty-required-field",
        "semantic-invalid-literature-scope",
        "semantic-material-receipts-not-empty",
    ),
)
def test_corrupt_active_legacy_v1_is_quarantined_before_runtime_upgrade(
    tmp_path: Path,
    corruption: str,
) -> None:
    data_root = prepare_data_root(tmp_path / corruption)
    _upgrade_to_revision(data_root.database, "0002_quest_initialization")
    legacy_draft = {
        "goal": "必须保留的 legacy Quest",
        "completion_criteria": "只在权威 v1 artifact 完整时升级",
        "key_configuration": "保留旧版关键配置",
        "literature_scope": "comprehensive",
        "initial_question_direction": "保留旧版初始方向",
        "material_receipts": [],
    }
    draft_json = json.dumps(
        legacy_draft, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    draft_hash = canonical_hash(legacy_draft)
    with sqlite3.connect(data_root.database) as connection:
        connection.execute(
            "INSERT INTO hc_quest_initializations "
            "(initialization_id, status, draft_revision, draft_json, draft_hash, "
            "proposal_revision, created_at, updated_at) VALUES "
            "('quest_init_corrupt_legacy', 'draft', 1, ?, ?, 0, 19.0, 19.0)",
            (draft_json, draft_hash),
        )
        connection.execute(
            "INSERT INTO hc_quest_draft_revisions "
            "(initialization_id, revision, draft_json, draft_hash, recorded_at) "
            "VALUES ('quest_init_corrupt_legacy', 1, ?, ?, 19.0)",
            (draft_json, draft_hash),
        )
        connection.commit()

    upgrade_database(data_root.database)
    with sqlite3.connect(data_root.database) as connection:
        if corruption == "invalid-initialization-json":
            connection.execute(
                "UPDATE hc_quest_initializations SET draft_json = '{' "
                "WHERE initialization_id = 'quest_init_corrupt_legacy'"
            )
        elif corruption == "initialization-hash-mismatch":
            connection.execute(
                "UPDATE hc_quest_initializations SET draft_hash = ? "
                "WHERE initialization_id = 'quest_init_corrupt_legacy'",
                ("f" * 64,),
            )
        elif corruption == "missing-revision-row":
            connection.execute(
                "DELETE FROM hc_quest_draft_revisions WHERE initialization_id = "
                "'quest_init_corrupt_legacy' AND revision = 1"
            )
        elif corruption == "revision-schema-mismatch":
            connection.execute(
                "UPDATE hc_quest_draft_revisions SET draft_schema_ref = "
                "'meta-research/quest-initialization-draft/v2' WHERE "
                "initialization_id = 'quest_init_corrupt_legacy' AND revision = 1"
            )
        elif corruption == "revision-value-mismatch":
            different_json = json.dumps(
                {**legacy_draft, "goal": "被篡改的 revision value"},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            connection.execute(
                "UPDATE hc_quest_draft_revisions SET draft_json = ? WHERE "
                "initialization_id = 'quest_init_corrupt_legacy' AND revision = 1",
                (different_json,),
            )
        elif corruption.startswith("semantic-"):
            semantic_drafts: dict[str, dict[str, object]] = {
                "semantic-empty-object": {},
                "semantic-arbitrary-object": {"unexpected": "not a v1 draft"},
                "semantic-missing-field": {
                    key: value
                    for key, value in legacy_draft.items()
                    if key != "key_configuration"
                },
                "semantic-invalid-field-type": {**legacy_draft, "goal": 7},
                "semantic-empty-required-field": {**legacy_draft, "goal": "  "},
                "semantic-invalid-literature-scope": {
                    **legacy_draft,
                    "literature_scope": "internet",
                },
                "semantic-material-receipts-not-empty": {
                    **legacy_draft,
                    "material_receipts": ["unaccepted-memory-ref"],
                },
            }
            semantic_draft = semantic_drafts[corruption]
            semantic_json = json.dumps(
                semantic_draft,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            semantic_hash = canonical_hash(semantic_draft)
            connection.execute(
                "UPDATE hc_quest_initializations SET draft_json = ?, draft_hash = ? "
                "WHERE initialization_id = 'quest_init_corrupt_legacy'",
                (semantic_json, semantic_hash),
            )
            connection.execute(
                "UPDATE hc_quest_draft_revisions SET draft_json = ?, draft_hash = ? "
                "WHERE initialization_id = 'quest_init_corrupt_legacy' AND revision = 1",
                (semantic_json, semantic_hash),
            )
        else:
            raise AssertionError(f"unknown corruption fixture: {corruption}")
        connection.commit()
        quarantined_initialization = connection.execute(
            "SELECT draft_revision, draft_json, draft_hash, draft_schema_ref FROM "
            "hc_quest_initializations WHERE initialization_id = "
            "'quest_init_corrupt_legacy'"
        ).fetchone()
        quarantined_revisions = connection.execute(
            "SELECT revision, draft_json, draft_hash, draft_schema_ref FROM "
            "hc_quest_draft_revisions WHERE initialization_id = "
            "'quest_init_corrupt_legacy' ORDER BY revision"
        ).fetchall()

    with pytest.raises(OwnerConflict) as raised:
        build_production_runtime(data_root)
    assert raised.value.code == "legacy_quest_draft_artifact_invalid"

    with sqlite3.connect(data_root.database) as connection:
        initialization = connection.execute(
            "SELECT draft_revision, draft_json, draft_hash, draft_schema_ref FROM "
            "hc_quest_initializations WHERE initialization_id = "
            "'quest_init_corrupt_legacy'"
        ).fetchone()
        revisions = connection.execute(
            "SELECT revision, draft_json, draft_hash, draft_schema_ref FROM "
            "hc_quest_draft_revisions WHERE initialization_id = "
            "'quest_init_corrupt_legacy' ORDER BY revision"
        ).fetchall()
        appended_revision_count = connection.execute(
            "SELECT count(*) FROM hc_quest_draft_revisions WHERE initialization_id = "
            "'quest_init_corrupt_legacy' AND revision > 1"
        ).fetchone()
        session_count = connection.execute(
            "SELECT count(*) FROM hc_intent_drafting_sessions WHERE initialization_id = "
            "'quest_init_corrupt_legacy'"
        ).fetchone()
        upgrade_event_count = connection.execute(
            "SELECT count(*) FROM durable_feed WHERE event_type = "
            "'human_collaboration.quest_draft_revised'"
        ).fetchone()
    assert initialization == quarantined_initialization
    assert revisions == quarantined_revisions
    assert appended_revision_count == (0,)
    assert session_count == (0,)
    assert upgrade_event_count == (0,)


def test_interrupted_sqlite_ddl_rolls_back_and_upgrade_can_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "interrupted.sqlite3"
    original_create_table = Operations.create_table
    failed_once = False

    def fail_during_quest_migration(self, table_name, *args, **kwargs):
        nonlocal failed_once
        if table_name == "hc_quest_initializations" and not failed_once:
            failed_once = True
            raise OSError("injected migration interruption")
        return original_create_table(self, table_name, *args, **kwargs)

    monkeypatch.setattr(Operations, "create_table", fail_during_quest_migration)
    with pytest.raises(OSError, match="injected migration interruption"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        tables_after_failure = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "research_memory_state" in tables_after_failure:
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(research_memory_state)"
                )
            }
            assert "formal_content_count" not in columns
        assert "hc_quest_initializations" not in tables_after_failure

    monkeypatch.setattr(Operations, "create_table", original_create_table)
    upgrade_database(database)
    upgrade_database(database)

    with sqlite3.connect(database) as connection:
        version = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(research_memory_state)")
        }
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert version == (schema_head(),)
    assert "formal_content_count" in columns
    assert "hc_quest_initializations" in tables
    assert "hc_proposal_generation_attempts" in tables


def test_interrupted_0003_ddl_rolls_back_the_whole_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "interrupted-0003.sqlite3"
    _upgrade_to_revision(database, "0002_quest_initialization")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO durable_feed "
            "(revision, event_type, payload_json, recorded_at) "
            "VALUES (1, 'before.0003', '{}', 23.0)"
        )
        connection.commit()

    original_create_table = Operations.create_table
    failed_once = False

    def fail_after_middle_table(self, table_name, *args, **kwargs):
        nonlocal failed_once
        created = original_create_table(self, table_name, *args, **kwargs)
        if table_name == "hc_proposal_generation_attempts" and not failed_once:
            failed_once = True
            raise OSError("injected 0003 migration interruption")
        return created

    monkeypatch.setattr(Operations, "create_table", fail_after_middle_table)
    with pytest.raises(OSError, match="injected 0003 migration interruption"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        version_after_failure = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        initialization_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(hc_quest_initializations)")
        }
        tables_after_failure = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        preserved = connection.execute(
            "SELECT event_type, payload_json, recorded_at FROM durable_feed "
            "WHERE revision = 1"
        ).fetchone()

    assert version_after_failure == ("0002_quest_initialization",)
    assert "draft_schema_ref" not in initialization_columns
    assert "ar_host_capability_snapshots" not in tables_after_failure
    assert "hc_proposal_generation_attempts" not in tables_after_failure
    assert preserved == ("before.0003", "{}", 23.0)

    monkeypatch.setattr(Operations, "create_table", original_create_table)
    upgrade_database(database)
    upgrade_database(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (schema_head(),)


def test_process_exit_mid_0003_ddl_recovers_on_the_next_upgrade(
    tmp_path: Path,
) -> None:
    database = tmp_path / "process-exit-0003.sqlite3"
    _upgrade_to_revision(database, "0002_quest_initialization")
    child = """
import os
import sys
from pathlib import Path
from alembic.operations import Operations
from meta_research.migration import upgrade_database

original_create_table = Operations.create_table

def exit_after_middle_table(self, table_name, *args, **kwargs):
    created = original_create_table(self, table_name, *args, **kwargs)
    if table_name == "hc_proposal_generation_attempts":
        os._exit(91)
    return created

Operations.create_table = exit_after_middle_table
upgrade_database(Path(sys.argv[1]))
"""

    interrupted = subprocess.run(
        [sys.executable, "-c", child, str(database)],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert interrupted.returncode == 91, interrupted.stderr

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == ("0002_quest_initialization",)
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(hc_quest_initializations)")
        }
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert "draft_schema_ref" not in columns
    assert "hc_proposal_generation_attempts" not in tables

    upgrade_database(database)
    upgrade_database(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (schema_head(),)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_forward_only_0003_preserves_existing_data_and_is_repeatable(
    tmp_path: Path,
) -> None:
    database = tmp_path / "upgrade-from-0002.sqlite3"
    _upgrade_to_revision(database, "0002_quest_initialization")

    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO durable_feed "
            "(revision, event_type, payload_json, recorded_at) "
            "VALUES (1, 'legacy.event', '{\"kept\":true}', 17.0)"
        )
        connection.execute(
            "INSERT INTO auth_sessions "
            "(session_hash, csrf_hash, created_at, expires_at, revoked_at) "
            "VALUES (?, ?, 18.0, 1800.0, NULL)",
            ("a" * 64, "b" * 64),
        )
        connection.execute(
            "INSERT INTO hc_quest_initializations "
            "(initialization_id, status, draft_revision, draft_json, draft_hash, "
            "proposal_revision, created_at, updated_at) "
            "VALUES ('quest_init_legacy', 'draft', 1, ?, ?, 0, 19.0, 19.0)",
            ('{"goal":"legacy"}', "c" * 64),
        )
        connection.execute(
            "INSERT INTO hc_quest_draft_revisions "
            "(initialization_id, revision, draft_json, draft_hash, recorded_at) "
            "VALUES ('quest_init_legacy', 1, ?, ?, 19.0)",
            ('{"goal":"legacy"}', "c" * 64),
        )
        connection.execute(
            "INSERT INTO hc_quest_initializations "
            "(initialization_id, status, draft_revision, draft_json, draft_hash, "
            "proposal_revision, proposal_ref, proposal_json, proposal_hash, "
            "proposal_basis_revision, proposal_basis_hash, created_at, updated_at) "
            "VALUES ('quest_init_legacy_proposal', 'cancelled', 1, ?, ?, 1, "
            "'question_proposal_legacy', ?, ?, 1, ?, 20.0, 20.0)",
            (
                '{"goal":"legacy proposal"}',
                "d" * 64,
                '{"title":"kept"}',
                "e" * 64,
                "d" * 64,
            ),
        )
        connection.execute(
            "INSERT INTO hc_quest_draft_revisions "
            "(initialization_id, revision, draft_json, draft_hash, recorded_at) "
            "VALUES ('quest_init_legacy_proposal', 1, ?, ?, 20.0)",
            ('{"goal":"legacy proposal"}', "d" * 64),
        )
        connection.execute(
            "INSERT INTO hc_question_proposals "
            "(proposal_ref, initialization_id, revision, basis_revision, basis_hash, "
            "content_json, proposal_hash, recorded_at) VALUES "
            "('question_proposal_legacy', 'quest_init_legacy_proposal', 1, 1, ?, "
            "?, ?, 20.0)",
            ("d" * 64, '{"title":"kept"}', "e" * 64),
        )
        connection.commit()

    upgrade_database(database)
    upgrade_database(database)

    with sqlite3.connect(database) as connection:
        version = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        feed = connection.execute(
            "SELECT event_type, payload_json, recorded_at FROM durable_feed "
            "WHERE revision = 1"
        ).fetchone()
        auth = connection.execute(
            "SELECT session_hash, csrf_hash, created_at, expires_at, revoked_at "
            "FROM auth_sessions WHERE session_hash = ?",
            ("a" * 64,),
        ).fetchone()
        initialization = connection.execute(
            "SELECT status, draft_json, draft_hash, draft_schema_ref "
            "FROM hc_quest_initializations "
            "WHERE initialization_id = 'quest_init_legacy'"
        ).fetchone()
        revision = connection.execute(
            "SELECT draft_json, draft_hash, draft_schema_ref "
            "FROM hc_quest_draft_revisions "
            "WHERE initialization_id = 'quest_init_legacy' AND revision = 1"
        ).fetchone()
        proposal = connection.execute(
            "SELECT content_json, proposal_hash, schema_ref "
            "FROM hc_question_proposals "
            "WHERE proposal_ref = 'question_proposal_legacy'"
        ).fetchone()
        new_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        new_indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }
        foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        quick_check = connection.execute("PRAGMA quick_check").fetchone()

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO hc_quest_initializations "
                "(initialization_id, status, draft_revision, draft_json, draft_hash, "
                "proposal_revision, created_at, updated_at) "
                "VALUES ('quest_init_second_active', 'draft', 1, '{}', ?, 0, 20.0, 20.0)",
                ("d" * 64,),
            )

    assert version == (schema_head(),)
    assert feed == ("legacy.event", '{"kept":true}', 17.0)
    assert auth == ("a" * 64, "b" * 64, 18.0, 1800.0, None)
    assert initialization == (
        "draft",
        '{"goal":"legacy"}',
        "c" * 64,
        "meta-research/quest-initialization-draft/v1",
    )
    assert revision == (
        '{"goal":"legacy"}',
        "c" * 64,
        "meta-research/quest-initialization-draft/v1",
    )
    assert proposal == (
        '{"title":"kept"}',
        "e" * 64,
        "meta-research/question-proposal/v1",
    )
    assert {
        "ar_host_capability_snapshots",
        "hc_resource_envelopes",
        "hc_intent_drafting_sessions",
        "hc_intent_drafting_turns",
        "hc_proposal_generation_attempts",
        "hc_confirmation_preview_bindings",
        "hc_reconciliation_checkpoints",
        "hc_reconciliation_attempts",
        "ae_stage_run_requests",
        "ar_stage_runs",
        "ar_stage_sessions",
        "ar_stage_attempts",
        "ar_execution_fences",
        "ar_stage_provider_invocations",
        "rm_idea_outcome_contents",
        "rg_idea_outcome_decisions",
        "ae_stage_commits",
    } <= new_tables
    assert "ix_durable_feed_event_type_revision" in new_indexes
    assert "uq_ar_stage_sessions_native_session_ref" in new_indexes
    assert "ix_ar_stage_provider_invocations_status" in new_indexes
    assert foreign_key_errors == []
    assert quick_check == ("ok",)


def test_interrupted_0004_rolls_back_owner_counters_and_idea_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "interrupted-0004.sqlite3"
    _upgrade_to_revision(database, "0003_quest_direct_web")
    original_create_table = Operations.create_table
    failed_once = False

    def fail_after_runtime_table(self, table_name, *args, **kwargs):
        nonlocal failed_once
        created = original_create_table(self, table_name, *args, **kwargs)
        if table_name == "ar_stage_sessions" and not failed_once:
            failed_once = True
            raise OSError("injected 0004 migration interruption")
        return created

    monkeypatch.setattr(Operations, "create_table", fail_after_runtime_table)
    with pytest.raises(OSError, match="injected 0004 migration interruption"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == ("0003_quest_direct_web",)
        ae_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(advancement_engine_state)")
        }
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert "stage_request_count" not in ae_columns
    assert "ae_stage_run_requests" not in tables
    assert "ar_stage_runs" not in tables
    assert "ar_stage_sessions" not in tables

    monkeypatch.setattr(Operations, "create_table", original_create_table)
    upgrade_database(database)
    upgrade_database(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (schema_head(),)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_interrupted_0005_rolls_back_and_converges_on_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "interrupted-0005.sqlite3"
    _upgrade_to_revision(database, "0004_idea_stage")
    original_create_table = Operations.create_table
    failed_once = False

    def fail_after_intake_table(self, table_name, *args, **kwargs):
        nonlocal failed_once
        created = original_create_table(self, table_name, *args, **kwargs)
        if table_name == "rm_asset_intakes" and not failed_once:
            failed_once = True
            raise OSError("injected 0005 migration interruption")
        return created

    monkeypatch.setattr(Operations, "create_table", fail_after_intake_table)
    with pytest.raises(OSError, match="injected 0005 migration interruption"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == ("0004_idea_stage",)
        rm_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(research_memory_state)")
        }
        rg_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(research_graph_state)")
        }
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert "asset_version_count" not in rm_columns
    assert "asset_role_count" not in rg_columns
    assert "rm_assets" not in tables
    assert "rm_asset_versions" not in tables
    assert "rm_asset_intakes" not in tables

    monkeypatch.setattr(Operations, "create_table", original_create_table)
    upgrade_database(database)
    upgrade_database(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (schema_head(),)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_0005_backfills_existing_rm_contents_without_changing_identity_or_receipts(
    tmp_path: Path,
) -> None:
    database = tmp_path / "upgrade-from-0004.sqlite3"
    _upgrade_to_revision(database, "0004_idea_stage")
    formal_value = {"schema_ref": "legacy-question", "title": "kept exactly"}
    formal_json = json.dumps(
        formal_value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    formal_hash = canonical_hash(formal_value)
    idea_value = {
        "schema_ref": "legacy-idea",
        "outcome": {"kind": "no_viable_candidate"},
    }
    idea_json = json.dumps(
        idea_value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    idea_hash = canonical_hash(idea_value)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO rm_formal_question_contents "
            "(content_ref, initialization_id, quest_ref, quest_receipt_ref, "
            "quest_receipt_hash, proposal_ref, proposal_hash, confirmation_ref, "
            "confirmation_hash, content_hash, schema_ref, content_json, "
            "object_path, receipt_ref, receipt_hash, accepted_at) VALUES "
            "('question_content_kept', 'quest_init_kept', 'quest_kept', "
            "'quest_receipt_kept', ?, 'proposal_kept', ?, 'confirmation_kept', "
            "?, ?, 'meta-research/formal-question-content/v1', ?, "
            "'formal-question-content/aa/kept.json', "
            "'rm_question_receipt_kept', ?, 41.0)",
            (
                "1" * 64,
                "2" * 64,
                "3" * 64,
                formal_hash,
                formal_json,
                "4" * 64,
            ),
        )
        # Foreign-key parents are irrelevant to this lossless RM transform.  The
        # legacy row itself is the migration input under test.
        connection.execute(
            "INSERT INTO rm_idea_outcome_contents "
            "(content_ref, request_ref, run_ref, attempt_ref, fence_ref, "
            "submission_ref, outcome_kind, outcome_json, outcome_hash, "
            "reviewed_draft_json, reviewed_draft_hash, review_json, review_hash, "
            "payload_json, payload_hash, object_path, execution_receipt_ref, "
            "execution_receipt_hash, receipt_ref, receipt_hash, accepted_at) "
            "VALUES ('idea_content_kept', 'request_kept', 'run_kept', "
            "'attempt_kept', 'fence_kept', 'submission_kept', "
            "'no_viable_candidate', '{}', ?, '{}', ?, '{}', ?, ?, ?, "
            "'idea-outcome-content/bb/kept.json', 'execution_receipt_kept', ?, "
            "'rm_idea_receipt_kept', ?, 42.0)",
            (
                "5" * 64,
                "6" * 64,
                "7" * 64,
                idea_json,
                idea_hash,
                "8" * 64,
                "9" * 64,
            ),
        )
        connection.commit()

    _upgrade_to_revision(database, "0005_research_assets")
    _upgrade_to_revision(database, "0005_research_assets")

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == ("0005_research_assets",)
        original_formal = connection.execute(
            "SELECT content_ref, content_hash, object_path, receipt_ref, "
            "receipt_hash FROM rm_formal_question_contents"
        ).fetchone()
        original_idea = connection.execute(
            "SELECT content_ref, payload_hash, object_path, receipt_ref, "
            "receipt_hash FROM rm_idea_outcome_contents"
        ).fetchone()
        versions = connection.execute(
            "SELECT version_ref, asset_ref, version_number, content_hash, "
            "acceptance_kind, receipt_ref, receipt_hash, manifest_json "
            "FROM rm_asset_versions ORDER BY accepted_at"
        ).fetchall()
        custodies = connection.execute(
            "SELECT version_ref, custody_mode, receipt_ref, receipt_hash "
            "FROM rm_asset_custodies ORDER BY version_ref"
        ).fetchall()
        counters = connection.execute(
            "SELECT asset_count, asset_version_count, object_count "
            "FROM research_memory_state "
            "WHERE singleton = 'owner'"
        ).fetchone()
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)

    assert original_formal == (
        "question_content_kept",
        formal_hash,
        "formal-question-content/aa/kept.json",
        "rm_question_receipt_kept",
        "4" * 64,
    )
    assert original_idea == (
        "idea_content_kept",
        idea_hash,
        "idea-outcome-content/bb/kept.json",
        "rm_idea_receipt_kept",
        "9" * 64,
    )
    assert [row[:7] for row in versions] == [
        (
            "question_content_kept",
            "question_content_kept",
            1,
            formal_hash,
            "question_content_acceptance",
            "rm_question_receipt_kept",
            "4" * 64,
        ),
        (
            "idea_content_kept",
            "idea_content_kept",
            1,
            idea_hash,
            "idea_outcome_content_acceptance",
            "rm_idea_receipt_kept",
            "9" * 64,
        ),
    ]
    assert json.loads(versions[0][7])["entries"][0]["object_path"] == (
        "formal-question-content/aa/kept.json"
    )
    assert json.loads(versions[1][7])["entries"][0]["object_path"] == (
        "idea-outcome-content/bb/kept.json"
    )
    assert custodies == [
        (
            "idea_content_kept",
            "managed",
            "rm_idea_receipt_kept",
            "9" * 64,
        ),
        (
            "question_content_kept",
            "managed",
            "rm_question_receipt_kept",
            "4" * 64,
        ),
    ]
    assert counters == (2, 2, 0)

    clean_db = tmp_path / "upgrade-from-0004-head.sqlite3"
    _upgrade_to_revision(clean_db, "0004_idea_stage")
    with sqlite3.connect(clean_db) as connection:
        connection.execute(
            "INSERT INTO rm_formal_question_contents "
            "(content_ref, initialization_id, quest_ref, quest_receipt_ref, "
            "quest_receipt_hash, proposal_ref, proposal_hash, confirmation_ref, "
            "confirmation_hash, content_hash, schema_ref, content_json, "
            "object_path, receipt_ref, receipt_hash, accepted_at) VALUES "
            "('question_content_kept', 'quest_init_kept', 'quest_kept', "
            "'quest_receipt_kept', ?, 'proposal_kept', ?, 'confirmation_kept', "
            "?, ?, 'meta-research/formal-question-content/v1', ?, "
            "'formal-question-content/aa/kept.json', "
            "'rm_question_receipt_kept', ?, 41.0)",
            ("1" * 64, "2" * 64, "3" * 64, formal_hash, formal_json, "4" * 64),
        )
        connection.commit()
    upgrade_database(clean_db)
    upgrade_database(clean_db)
    with sqlite3.connect(clean_db) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (schema_head(),)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert connection.execute(
            "SELECT version_ref FROM rm_asset_versions WHERE version_ref = 'question_content_kept'"
        ).fetchall() == [("question_content_kept",)]
        assert connection.execute(
            "SELECT version_ref FROM rm_asset_custodies WHERE version_ref = 'question_content_kept'"
        ).fetchall() == [("question_content_kept",)]
        assert connection.execute(
            "SELECT asset_count, asset_version_count, object_count FROM research_memory_state WHERE singleton = 'owner'"
        ).fetchone() == (1, 1, 1)


def test_0006_upgrades_an_existing_0005_database_and_backfills_managed_registry(
    tmp_path: Path,
) -> None:
    database = tmp_path / "upgrade-from-existing-0005.sqlite3"
    _upgrade_to_revision(database, "0005_research_assets")
    payload = b"accepted before migration 0006\n"
    digest = hashlib.sha256(payload).hexdigest()
    object_path = f"assets/{digest[:2]}/{digest}"
    manifest = {
        "schema_ref": "meta-research/asset-manifest/v1",
        "kind": "file",
        "entries": [
            {
                "path": "pre-0006.txt",
                "sha256": digest,
                "size": len(payload),
                "object_path": object_path,
            }
        ],
    }
    manifest_json = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    inline_request = {
        "asset_ref": None,
        "asynchronous": True,
        "content_base64": "YmlnLXBheWxvYWQ=",
        "custody_mode": "managed",
        "display_name": "payload.txt",
        "media_type": "text/plain",
        "provenance": {},
        "source_kind": "file",
        "source_locator": None,
    }
    inline_request_json = json.dumps(
        inline_request, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    locator_request = {
        **inline_request,
        "content_base64": None,
        "custody_mode": "linked_local",
        "display_name": "linked.txt",
        "source_kind": "local_path",
        "source_locator": "/absolute/legacy/source.txt",
    }
    locator_request_json = json.dumps(
        locator_request, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == ("0005_research_assets",)
        assert (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                "AND name = 'rm_managed_objects'"
            ).fetchone()
            is None
        )
        connection.execute(
            "INSERT INTO rm_assets (asset_ref, created_at) VALUES "
            "('asset_pre_0006', 51.0)"
        )
        connection.execute(
            "INSERT INTO rm_asset_versions (version_ref, asset_ref, "
            "version_number, source_kind, display_name, media_type, content_hash, "
            "manifest_json, manifest_hash, byte_count, provenance_json, "
            "provenance_hash, acceptance_kind, receipt_ref, receipt_hash, "
            "accepted_at) VALUES ('asset_version_pre_0006', 'asset_pre_0006', 1, "
            "'text', 'pre-0006.txt', 'text/plain', ?, ?, ?, ?, '{}', ?, "
            "'asset_acceptance', 'receipt_pre_0006', ?, 51.0)",
            (
                digest,
                manifest_json,
                canonical_hash(manifest),
                len(payload),
                canonical_hash({}),
                "a" * 64,
            ),
        )
        connection.execute(
            "INSERT INTO rm_asset_custodies (custody_ref, version_ref, "
            "custody_mode, source_locator, receipt_kind, receipt_ref, "
            "receipt_hash, established_at) VALUES ('custody_pre_0006', "
            "'asset_version_pre_0006', 'managed', NULL, 'asset_acceptance', "
            "'receipt_pre_0006', ?, 51.0)",
            ("a" * 64,),
        )
        for job_ref, request_json in (
            ("job_legacy_inline", inline_request_json),
            ("job_legacy_locator", locator_request_json),
        ):
            connection.execute(
                "INSERT INTO rm_asset_intakes (job_ref, idempotency_key, "
                "request_json, request_hash, status, failure_code, attempt_count, "
                "completed_at, created_at, updated_at) VALUES (?, ?, ?, ?, "
                "'failed', 'legacy_failure', 1, 51.0, 50.0, 51.0)",
                (
                    job_ref,
                    f"key_{job_ref}",
                    request_json,
                    hashlib.sha256(request_json.encode("utf-8")).hexdigest(),
                ),
            )
        connection.commit()

    upgrade_database(database)
    upgrade_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (schema_head(),)
        assert connection.execute(
            "SELECT object_path, content_hash, byte_count FROM rm_managed_objects"
        ).fetchone() == (object_path, digest, len(payload))
        assert connection.execute(
            "SELECT object_count FROM research_memory_state WHERE singleton = 'owner'"
        ).fetchone() == (1,)
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "rm_asset_repair_commands",
            "rm_asset_verification_observations",
            "rm_asset_verification_state",
            "rg_asset_role_commands",
        } <= tables
        assert connection.execute(
            "SELECT integrity, availability, next_verify_at FROM "
            "rm_asset_verification_observations WHERE version_ref = "
            "'asset_version_pre_0006'"
        ).fetchone() == ("unknown", "unknown", 0.0)
        inline_stored = connection.execute(
            "SELECT request_json, request_source_kind, request_custody_mode, "
            "request_payload_scrubbed FROM rm_asset_intakes WHERE job_ref = "
            "'job_legacy_inline'"
        ).fetchone()
        assert inline_stored == (
            '{"custody_mode":"managed","payload_scrubbed":true,"source_kind":"file"}',
            "file",
            "managed",
            1,
        )
        locator_stored = connection.execute(
            "SELECT request_json, request_payload_scrubbed FROM "
            "rm_asset_intakes WHERE job_ref = 'job_legacy_locator'"
        ).fetchone()
        assert locator_stored == (
            '{"custody_mode":"linked_local","payload_scrubbed":true,'
            '"source_kind":"local_path"}',
            1,
        )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_0006_preserves_0005_linked_and_nonportable_asset_facts_fail_closed(
    tmp_path: Path,
) -> None:
    data_root = prepare_data_root(tmp_path / "legacy-asset-compatibility")
    _upgrade_to_revision(data_root.database, "0005_research_assets")
    linked_source = tmp_path / "legacy-linked.txt"
    linked_payload = b"linked bytes accepted by the 0005 contract\n"
    linked_source.write_bytes(linked_payload)
    managed_payload = b"managed bytes with a nonportable historical name\n"

    def accepted_asset_values(
        *,
        suffix: str,
        payload: bytes,
        custody_mode: str,
        path: str,
        object_path: str | None,
        source_locator: str | None,
    ) -> dict[str, object]:
        asset_ref = f"asset_legacy_{suffix}"
        version_ref = f"asset_version_legacy_{suffix}"
        digest = hashlib.sha256(payload).hexdigest()
        manifest = {
            "schema_ref": "meta-research/asset-manifest/v1",
            "kind": "file",
            "entries": [
                {
                    "path": path,
                    "sha256": digest,
                    "size": len(payload),
                    "object_path": object_path,
                }
            ],
        }
        provenance = {"source_kind": "local_path"}
        manifest_json = json.dumps(
            manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        provenance_json = json.dumps(
            provenance, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        bindings = {
            "asset_ref": asset_ref,
            "version_number": 1,
            "source_kind": "local_path",
            "display_name": path,
            "media_type": "text/plain",
            "content_hash": digest,
            "manifest_hash": canonical_hash(manifest),
            "byte_count": len(payload),
            "provenance_hash": canonical_hash(provenance),
            "custody_modes": [custody_mode],
        }
        receipt_hash = canonical_hash(
            {
                "schema_ref": "meta-research/owner-acceptance-receipt/v1",
                "issuer": "research_memory",
                "kind": "asset_acceptance",
                "subject_ref": version_ref,
                "bindings": bindings,
            }
        )
        return {
            **bindings,
            "version_ref": version_ref,
            "manifest_json": manifest_json,
            "provenance_json": provenance_json,
            "receipt_ref": f"receipt_legacy_{suffix}",
            "receipt_hash": receipt_hash,
            "custody_ref": f"custody_legacy_{suffix}",
            "custody_mode": custody_mode,
            "source_locator": source_locator,
        }

    linked = accepted_asset_values(
        suffix="linked",
        payload=linked_payload,
        custody_mode="linked_local",
        path=linked_source.name,
        object_path=None,
        source_locator=str(linked_source.resolve()),
    )
    managed_object_path = (
        f"assets/{hashlib.sha256(managed_payload).hexdigest()[:2]}/"
        f"{hashlib.sha256(managed_payload).hexdigest()}"
    )
    managed = accepted_asset_values(
        suffix="managed",
        payload=managed_payload,
        custody_mode="managed",
        path="C:poison.txt",
        object_path=managed_object_path,
        source_locator=None,
    )
    managed_path = data_root.objects / managed_object_path
    managed_path.parent.mkdir(parents=True, exist_ok=True)
    managed_path.write_bytes(managed_payload)
    with sqlite3.connect(data_root.database) as connection:
        for accepted in (linked, managed):
            connection.execute(
                "INSERT INTO rm_assets (asset_ref, created_at) VALUES (?, 51.0)",
                (accepted["asset_ref"],),
            )
            connection.execute(
                "INSERT INTO rm_asset_versions (version_ref, asset_ref, "
                "version_number, source_kind, display_name, media_type, "
                "content_hash, manifest_json, manifest_hash, byte_count, "
                "provenance_json, provenance_hash, acceptance_kind, receipt_ref, "
                "receipt_hash, accepted_at) VALUES (?, ?, 1, 'local_path', ?, "
                "'text/plain', ?, ?, ?, ?, ?, ?, 'asset_acceptance', ?, ?, 51.0)",
                (
                    accepted["version_ref"],
                    accepted["asset_ref"],
                    accepted["display_name"],
                    accepted["content_hash"],
                    accepted["manifest_json"],
                    accepted["manifest_hash"],
                    accepted["byte_count"],
                    accepted["provenance_json"],
                    accepted["provenance_hash"],
                    accepted["receipt_ref"],
                    accepted["receipt_hash"],
                ),
            )
            connection.execute(
                "INSERT INTO rm_asset_custodies (custody_ref, version_ref, "
                "custody_mode, source_locator, receipt_kind, receipt_ref, "
                "receipt_hash, established_at) VALUES (?, ?, ?, ?, "
                "'asset_acceptance', ?, ?, 51.0)",
                (
                    accepted["custody_ref"],
                    accepted["version_ref"],
                    accepted["custody_mode"],
                    accepted["source_locator"],
                    accepted["receipt_ref"],
                    accepted["receipt_hash"],
                ),
            )
        legacy_linked_request = {
            "asset_ref": None,
            "asynchronous": False,
            "content_base64": None,
            "custody_mode": "linked_local",
            "display_name": linked_source.name,
            "media_type": "text/plain",
            "provenance": {},
            "source_kind": "local_path",
            "source_locator": str(linked_source.resolve()),
        }
        legacy_linked_request_json = json.dumps(
            legacy_linked_request,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        connection.execute(
            "INSERT INTO rm_asset_intakes (job_ref, idempotency_key, "
            "request_json, request_hash, status, asset_ref, version_ref, "
            "attempt_count, completed_at, created_at, updated_at) VALUES "
            "('job_legacy_linked', 'key_legacy_linked', ?, ?, 'accepted', ?, ?, "
            "1, 51.0, 50.0, 51.0)",
            (
                legacy_linked_request_json,
                hashlib.sha256(legacy_linked_request_json.encode("utf-8")).hexdigest(),
                linked["asset_ref"],
                linked["version_ref"],
            ),
        )
        connection.execute(
            "UPDATE research_memory_state SET asset_count = 2, "
            "asset_version_count = 2 WHERE singleton = 'owner'"
        )
        connection.commit()

    upgrade_database(data_root.database)
    runtime = build_production_runtime(data_root)
    try:
        projected = runtime.projection.query_snapshot()["research_assets"]
        assert {item["memory_ref"] for item in projected["items"]} == {
            linked["version_ref"],
            managed["version_ref"],
        }
        assert all(item["verification_pending"] for item in projected["items"])
        inventory = {
            item.memory_ref: item
            for item in runtime.owners.research_memory.query_asset_inventory()
        }
        assert (
            inventory[str(linked["version_ref"])].integrity,
            inventory[str(linked["version_ref"])].availability,
        ) == ("verified", "available")
        assert (
            inventory[str(managed["version_ref"])].integrity,
            inventory[str(managed["version_ref"])].availability,
        ) == ("verified", "available")
        linked_custody = runtime.owners.research_memory.query_asset_custodies(
            str(linked["version_ref"])
        )[0]
        assert linked_custody.source_locator == str(linked_source.resolve())
        assert linked_custody.locator_receipted is True
        assert linked_custody.receipt.kind == "asset_acceptance"
        assert linked_custody.established_at == 51.0
        assert linked_custody.locator_receipt is not None
        assert linked_custody.locator_receipt.kind == ("asset_custody_locator_migrated")
        assert linked_custody.locator_bound_at is not None
        assert linked_custody.locator_bound_at > linked_custody.established_at
        assert (
            runtime.owners.research_memory.materialize_asset(
                str(linked["version_ref"])
            ).content
            == linked_payload
        )
        with pytest.raises(OwnerConflict, match="asset_materialization_unsupported"):
            runtime.owners.research_memory.materialize_asset(
                str(managed["version_ref"])
            )
    finally:
        runtime.close()


def test_interrupted_0007_rolls_back_typed_runs_and_snapshot_bindings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "interrupted-0007.sqlite3"
    _upgrade_to_revision(database, "0006_research_asset_recovery")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO durable_feed (revision, event_type, payload_json, "
            "recorded_at) VALUES (1, 'before.0007', '{}', 71.0)"
        )
        connection.commit()

    original_create_table = Operations.create_table
    failed_once = False

    def fail_after_session_table(self, table_name, *args, **kwargs):
        nonlocal failed_once
        created = original_create_table(self, table_name, *args, **kwargs)
        if table_name == "ar_deepfetch_sessions" and not failed_once:
            failed_once = True
            raise OSError("injected 0007 migration interruption")
        return created

    monkeypatch.setattr(Operations, "create_table", fail_after_session_table)
    with pytest.raises(OSError, match="injected 0007 migration interruption"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == ("0006_research_asset_recovery",)
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        ar_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(agent_runtime_state)")
        }
        proposal_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(hc_question_proposals)")
        }
        preview_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(hc_confirmation_preview_bindings)"
            )
        }
        preserved = connection.execute(
            "SELECT event_type, payload_json, recorded_at FROM durable_feed "
            "WHERE revision = 1"
        ).fetchone()
    assert "hc_deepfetch_requests" not in tables
    assert "ar_deepfetch_sessions" not in tables
    assert "deepfetch_run_count" not in ar_columns
    assert "literature_snapshot_ref" not in proposal_columns
    assert "literature_snapshot_hash" not in preview_columns
    assert preserved == ("before.0007", "{}", 71.0)

    monkeypatch.setattr(Operations, "create_table", original_create_table)
    upgrade_database(database)
    upgrade_database(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (schema_head(),)
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        ar_state = connection.execute(
            "SELECT deepfetch_run_count, deepfetch_completed_run_count, "
            "deepfetch_attempt_count, deepfetch_session_count FROM "
            "agent_runtime_state WHERE singleton = 'owner'"
        ).fetchone()
        rm_state = connection.execute(
            "SELECT literature_snapshot_count FROM research_memory_state "
            "WHERE singleton = 'owner'"
        ).fetchone()
        foreign_key_failures = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
    assert {
        "hc_deepfetch_requests",
        "ar_deepfetch_runs",
        "ar_deepfetch_sessions",
        "ar_deepfetch_attempts",
        "rm_literature_snapshots",
    }.issubset(tables)
    assert ar_state == (0, 0, 0, 0)
    assert rm_state == (0,)
    assert foreign_key_failures == []
    assert integrity == ("ok",)


def test_interrupted_0008_rolls_back_acquisition_sessions_and_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "interrupted-0008.sqlite3"
    _upgrade_to_revision(database, "0007_first_question_deepfetch")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO durable_feed (revision, event_type, payload_json, "
            "recorded_at) VALUES (1, 'before.0008', '{}', 81.0)"
        )
        connection.commit()

    original_create_table = Operations.create_table
    failed_once = False

    def fail_after_acquisition_session(self, table_name, *args, **kwargs):
        nonlocal failed_once
        created = original_create_table(self, table_name, *args, **kwargs)
        if table_name == "ar_acquisition_sessions" and not failed_once:
            failed_once = True
            raise OSError("injected 0008 migration interruption")
        return created

    monkeypatch.setattr(
        Operations,
        "create_table",
        fail_after_acquisition_session,
    )
    with pytest.raises(OSError, match="injected 0008 migration interruption"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        version = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        runtime_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(agent_runtime_state)")
        }
        request_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(hc_deepfetch_requests)")
        }
        preserved = connection.execute(
            "SELECT event_type, payload_json, recorded_at FROM durable_feed "
            "WHERE revision = 1"
        ).fetchone()
    assert version == ("0007_first_question_deepfetch",)
    assert "ar_acquisition_sessions" not in tables
    assert "ar_acquisition_requests" not in tables
    assert "acquisition_session_count" not in runtime_columns
    assert "acquisition_session_ref" not in request_columns
    assert preserved == ("before.0008", "{}", 81.0)

    monkeypatch.setattr(Operations, "create_table", original_create_table)
    upgrade_database(database)
    upgrade_database(database)
    with sqlite3.connect(database) as connection:
        version = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        runtime_state = connection.execute(
            "SELECT acquisition_session_count, acquisition_request_count, "
            "acquisition_active_slot_count FROM agent_runtime_state "
            "WHERE singleton = 'owner'"
        ).fetchone()
        request_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(hc_deepfetch_requests)")
        }
        foreign_key_failures = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
    assert version == (schema_head(),)
    assert {
        "ar_acquisition_sessions",
        "ar_acquisition_requests",
    }.issubset(tables)
    assert {
        "acquisition_session_ref",
        "acquisition_config_hash",
        "acquisition_runtime_binding_hash",
    }.issubset(request_columns)
    assert runtime_state == (0, 0, 0)
    assert foreign_key_failures == []
    assert integrity == ("ok",)


def test_0009_completed_initialization_becomes_recoverable_without_fake_auth(
    tmp_path: Path,
) -> None:
    database = tmp_path / "completed-before-0009.sqlite3"
    _upgrade_to_revision(database, "0008_quest_acquisition_session")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO hc_quest_initializations "
            "(initialization_id, status, draft_revision, draft_json, draft_hash, "
            "proposal_revision, created_at, updated_at) VALUES "
            "('completed_before_0009', 'completed', 1, '{}', ?, 0, 90.0, 91.0)",
            ("9" * 64,),
        )
        connection.execute(
            "INSERT INTO hc_reconciliation_checkpoints "
            "(initialization_id, state, first_missing_step, attempt_count, "
            "reason_code, next_retry_at, updated_at) VALUES "
            "('completed_before_0009', 'completed', NULL, 4, NULL, NULL, 91.0)"
        )
        connection.commit()

    _upgrade_to_revision(database, "0010_human_collaboration")
    with sqlite3.connect(database) as connection:
        version = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        checkpoint = connection.execute(
            "SELECT state, first_missing_step, attempt_count, reason_code, "
            "next_retry_at FROM hc_reconciliation_checkpoints WHERE "
            "initialization_id = 'completed_before_0009'"
        ).fetchone()
        authorization_count = connection.execute(
            "SELECT count(*) FROM hc_capability_authorizations"
        ).fetchone()
        checkpoint_ddl = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND "
            "name = 'hc_reconciliation_checkpoints'"
        ).fetchone()[0]
        attempt_ddl = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND "
            "name = 'hc_reconciliation_attempts'"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO hc_reconciliation_attempts "
            "(attempt_ref, initialization_id, step, attempt_number, outcome, "
            "reason_code, started_at, finished_at) VALUES "
            "('broad_auth_recovery', 'completed_before_0009', "
            "'broad_research_authorization', 1, 'accepted', NULL, 92.0, 93.0)"
        )
        connection.execute(
            "INSERT INTO hc_reconciliation_attempts "
            "(attempt_ref, initialization_id, step, attempt_number, outcome, "
            "reason_code, started_at, finished_at) VALUES "
            "('acquisition_recovery', 'completed_before_0009', "
            "'acquisition_session', 1, 'accepted', NULL, 94.0, 95.0)"
        )
        connection.commit()

    assert version == ("0010_human_collaboration",)
    assert checkpoint == (
        "partial",
        "broad_research_authorization",
        4,
        "broad_research_authorization_missing",
        0.0,
    )
    assert authorization_count == (0,)
    assert "broad_research_authorization" in checkpoint_ddl
    assert "acquisition_session" in checkpoint_ddl
    assert "broad_research_authorization" in attempt_ddl
    assert "acquisition_session" in attempt_ddl

    _downgrade_to_revision(database, "0009_manual_question_creation")
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == ("0009_manual_question_creation",)
        assert connection.execute(
            "SELECT state, first_missing_step, attempt_count, reason_code, "
            "next_retry_at FROM hc_reconciliation_checkpoints WHERE "
            "initialization_id = 'completed_before_0009'"
        ).fetchone() == ("completed", None, 4, None, None)
        assert (
            connection.execute("SELECT step FROM hc_reconciliation_attempts").fetchall()
            == []
        )
        checkpoint_ddl = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND "
            "name = 'hc_reconciliation_checkpoints'"
        ).fetchone()[0]
        attempt_ddl = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND "
            "name = 'hc_reconciliation_attempts'"
        ).fetchone()[0]
        assert "broad_research_authorization" not in checkpoint_ddl
        assert "acquisition_session" not in checkpoint_ddl
        assert "broad_research_authorization" not in attempt_ddl
        assert "acquisition_session" not in attempt_ddl
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_0009_first_reconcile_issues_one_marked_legacy_broad_authorization(
    tmp_path: Path,
) -> None:
    data_root = prepare_data_root(tmp_path / "legacy-broad-authorization")
    _upgrade_to_revision(data_root.database, "0008_quest_acquisition_session")
    with sqlite3.connect(data_root.database) as connection:
        legacy = _insert_completed_0008_quest(connection)
        connection.commit()
        stored_assertions = json.loads(
            connection.execute(
                "SELECT assertions_json FROM hc_confirmation_previews WHERE "
                "preview_ref = ?",
                (legacy["preview_ref"],),
            ).fetchone()[0]
        )
        assert len(stored_assertions) == 4
        assert not any(
            isinstance(assertion, dict)
            and assertion.get("owner") == "human_collaboration"
            for assertion in stored_assertions
        )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)

    upgrade_database(data_root.database)
    with sqlite3.connect(data_root.database) as connection:
        marker = connection.execute(
            "SELECT preview_ref, preview_hash, confirmation_ref, confirmation_hash, "
            "basis_kind, policy_schema_ref FROM "
            "hc_legacy_broad_authorization_bases WHERE initialization_id = ?",
            (legacy["initialization_id"],),
        ).fetchone()
        checkpoint = connection.execute(
            "SELECT state, first_missing_step, reason_code FROM "
            "hc_reconciliation_checkpoints WHERE initialization_id = ?",
            (legacy["initialization_id"],),
        ).fetchone()
        assert connection.execute(
            "SELECT count(*) FROM hc_capability_authorizations"
        ).fetchone() == (0,)
    assert marker == (
        legacy["preview_ref"],
        legacy["preview_hash"],
        legacy["confirmation_ref"],
        legacy["confirmation_hash"],
        "legacy_implicit_quest_confirmation_policy",
        "meta-research/trusted-local-broad/v1",
    )
    assert checkpoint == (
        "partial",
        "broad_research_authorization",
        "broad_research_authorization_missing",
    )

    runtime = build_production_runtime(data_root)
    try:
        human = runtime.owners.human_collaboration
        assert human.query_broad_research_authorization(legacy["quest_ref"]) is None
        assert human.reconcile_once()
        assert human.query_broad_research_authorization(legacy["quest_ref"]) is None
        with runtime._database.read() as connection:
            assert connection.exec_driver_sql(
                "SELECT COUNT(*) FROM hc_companion_sessions WHERE scope_ref=?",
                (f"quest:{legacy['quest_ref']}",),
            ).scalar_one() == 1
        assert human.reconcile_once()
        authorization = human.query_broad_research_authorization(legacy["quest_ref"])
        assert authorization is not None
        assert authorization["policy"]["schema_ref"] == (
            "meta-research/trusted-local-broad/v1"
        )
        assert authorization["target_assertion"]["bindings"]["basis_kind"] == (
            "legacy_implicit_quest_confirmation_policy"
        )
        assert authorization["target_assertion"] not in stored_assertions
        assert authorization["basis_preview_ref"] == legacy["preview_ref"]
        assert authorization["basis_preview_hash"] == legacy["preview_hash"]
        assert authorization["confirmation_receipt_ref"] == (legacy["confirmation_ref"])
        assert (
            authorization["confirmation_receipt_hash"] == (legacy["confirmation_hash"])
        )
        assert authorization["quest_receipt_ref"] == legacy["quest_receipt_ref"]
        assert authorization["quest_receipt_hash"] == (legacy["quest_receipt_hash"])
        assert authorization["receipt_ref"] not in {
            legacy["confirmation_ref"],
            legacy["quest_receipt_ref"],
        }
        authorization_receipt_ref = authorization["receipt_ref"]
        assert human.query_snapshot().facts["authorization_count"] == 1
    finally:
        runtime.close()

    with sqlite3.connect(data_root.database) as connection:
        assert connection.execute(
            "SELECT count(*) FROM hc_capability_authorizations WHERE "
            "authorization_kind = 'broad_research' AND quest_ref = ?",
            (legacy["quest_ref"],),
        ).fetchone() == (1,)
        assert connection.execute("SELECT count(*) FROM rg_quests").fetchone() == (1,)
        assert connection.execute(
            "SELECT receipt_ref, receipt_hash FROM rg_quests WHERE quest_ref = ?",
            (legacy["quest_ref"],),
        ).fetchone() == (
            legacy["quest_receipt_ref"],
            legacy["quest_receipt_hash"],
        )
        assert connection.execute(
            "SELECT count(*) FROM rm_formal_question_contents"
        ).fetchone() == (0,)
        assert connection.execute("SELECT count(*) FROM rg_questions").fetchone() == (
            0,
        )
        assert connection.execute(
            "SELECT count(*) FROM ae_initial_cycles"
        ).fetchone() == (0,)

    restarted = build_production_runtime(data_root)
    try:
        human = restarted.owners.human_collaboration
        replay = human.query_broad_research_authorization(legacy["quest_ref"])
        assert replay is not None
        assert replay["receipt_ref"] == authorization_receipt_ref
        human.reconcile_once()
        assert (
            human.query_broad_research_authorization(legacy["quest_ref"])["receipt_ref"]
            == authorization_receipt_ref
        )
        assert human.query_snapshot().facts["authorization_count"] == 1
    finally:
        restarted.close()

    with sqlite3.connect(data_root.database) as connection:
        connection.execute(
            "INSERT INTO hc_quest_initializations "
            "(initialization_id, status, draft_revision, draft_json, draft_hash, "
            "proposal_revision, confirmation_ref, confirmation_hash, "
            "confirmed_preview_ref, confirmed_preview_hash, created_at, "
            "updated_at) VALUES ('fresh_0009_confirmation', 'completed', 1, "
            "'{}', ?, 0, 'fresh_confirmation', ?, 'fresh_preview', ?, 200.0, "
            "200.0)",
            ("d" * 64, "e" * 64, "f" * 64),
        )
        connection.commit()
        assert connection.execute(
            "SELECT count(*) FROM hc_legacy_broad_authorization_bases WHERE "
            "initialization_id = 'fresh_0009_confirmation'"
        ).fetchone() == (0,)

    downgrade_database = tmp_path / "human-collaboration-downgrade.sqlite3"
    _upgrade_to_revision(downgrade_database, "0010_human_collaboration")
    _downgrade_to_revision(downgrade_database, "0009_manual_question_creation")
    with sqlite3.connect(downgrade_database) as connection:
        assert connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND "
            "name = 'hc_legacy_broad_authorization_bases'"
        ).fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_interrupted_0009_rolls_back_whole_revision_and_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "interrupted-0009.sqlite3"
    _upgrade_to_revision(database, "0008_quest_acquisition_session")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO durable_feed (revision, event_type, payload_json, "
            "recorded_at) VALUES (1, 'before.0009', '{}', 96.0)"
        )
        connection.execute(
            "INSERT INTO hc_quest_initializations "
            "(initialization_id, status, draft_revision, draft_json, draft_hash, "
            "proposal_revision, created_at, updated_at) VALUES "
            "('completed_during_0009', 'completed', 1, '{}', ?, 0, 96.0, 97.0)",
            ("a" * 64,),
        )
        connection.execute(
            "INSERT INTO hc_reconciliation_checkpoints "
            "(initialization_id, state, first_missing_step, attempt_count, "
            "reason_code, next_retry_at, updated_at) VALUES "
            "('completed_during_0009', 'completed', NULL, 2, NULL, NULL, 97.0)"
        )
        connection.commit()

    original_create_table = Operations.create_table
    failed_once = False

    def fail_after_authorization_table(self, table_name, *args, **kwargs):
        nonlocal failed_once
        created = original_create_table(self, table_name, *args, **kwargs)
        if table_name == "hc_capability_authorizations" and not failed_once:
            failed_once = True
            raise OSError("injected 0009 migration interruption")
        return created

    monkeypatch.setattr(
        Operations,
        "create_table",
        fail_after_authorization_table,
    )
    with pytest.raises(OSError, match="injected 0009 migration interruption"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        version_after_failure = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        tables_after_failure = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        collaboration_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(human_collaboration_state)"
            )
        }
        graph_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(research_graph_state)")
        }
        checkpoint = connection.execute(
            "SELECT state, first_missing_step, attempt_count, reason_code, "
            "next_retry_at FROM hc_reconciliation_checkpoints WHERE "
            "initialization_id = 'completed_during_0009'"
        ).fetchone()
        checkpoint_ddl = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND "
            "name = 'hc_reconciliation_checkpoints'"
        ).fetchone()[0]
        attempt_ddl = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND "
            "name = 'hc_reconciliation_attempts'"
        ).fetchone()[0]
        preserved = connection.execute(
            "SELECT event_type, payload_json, recorded_at FROM durable_feed "
            "WHERE revision = 1"
        ).fetchone()
        foreign_key_failures = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA quick_check").fetchone()

    assert version_after_failure == ("0008_quest_acquisition_session",)
    assert "hc_capability_authorizations" not in tables_after_failure
    assert "hc_legacy_broad_authorization_bases" not in tables_after_failure
    assert "owner_human_requests" not in tables_after_failure
    reconciliation_tables = {
        name for name in tables_after_failure if name.startswith("hc_reconciliation_")
    }
    assert reconciliation_tables == {
        "hc_reconciliation_checkpoints",
        "hc_reconciliation_attempts",
    }
    assert "human_response_count" not in collaboration_columns
    assert "human_request_count" not in graph_columns
    assert checkpoint == ("completed", None, 2, None, None)
    assert "broad_research_authorization" not in checkpoint_ddl
    assert "acquisition_session" not in checkpoint_ddl
    assert "broad_research_authorization" not in attempt_ddl
    assert "acquisition_session" not in attempt_ddl
    assert preserved == ("before.0009", "{}", 96.0)
    assert foreign_key_failures == []
    assert integrity == ("ok",)

    monkeypatch.setattr(Operations, "create_table", original_create_table)
    upgrade_database(database)
    upgrade_database(database)
    with sqlite3.connect(database) as connection:
        version = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        collaboration_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(human_collaboration_state)"
            )
        }
        graph_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(research_graph_state)")
        }
        checkpoint = connection.execute(
            "SELECT state, first_missing_step, attempt_count, reason_code, "
            "next_retry_at FROM hc_reconciliation_checkpoints WHERE "
            "initialization_id = 'completed_during_0009'"
        ).fetchone()
        authorization_count = connection.execute(
            "SELECT count(*) FROM hc_capability_authorizations"
        ).fetchone()
        checkpoint_ddl = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND "
            "name = 'hc_reconciliation_checkpoints'"
        ).fetchone()[0]
        attempt_ddl = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND "
            "name = 'hc_reconciliation_attempts'"
        ).fetchone()[0]
        preserved = connection.execute(
            "SELECT event_type, payload_json, recorded_at FROM durable_feed "
            "WHERE revision = 1"
        ).fetchone()
        foreign_key_failures = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA quick_check").fetchone()

    assert version == (schema_head(),)
    assert {
        "owner_human_requests",
        "hc_command_previews",
        "hc_legacy_broad_authorization_bases",
        "hc_capability_authorizations",
    }.issubset(tables)
    assert {
        "human_response_count",
        "companion_session_count",
        "pending_companion_turn_count",
        "soft_constraint_count",
    }.issubset(collaboration_columns)
    assert "human_request_count" in graph_columns
    assert checkpoint == (
        "partial",
        "broad_research_authorization",
        2,
        "broad_research_authorization_missing",
        0.0,
    )
    assert authorization_count == (0,)
    assert "broad_research_authorization" in checkpoint_ddl
    assert "acquisition_session" in checkpoint_ddl
    assert "broad_research_authorization" in attempt_ddl
    assert "acquisition_session" in attempt_ddl
    assert preserved == ("before.0009", "{}", 96.0)
    assert foreign_key_failures == []
    assert integrity == ("ok",)


def test_0003_workflow_tables_enforce_lineage_and_paired_state(
    tmp_path: Path,
) -> None:
    database = tmp_path / "0003-constraints.sqlite3"
    upgrade_database(database)

    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO hc_quest_initializations "
            "(initialization_id, status, draft_revision, draft_json, draft_hash, "
            "proposal_revision, created_at, updated_at) "
            "VALUES ('quest_init_constraints', 'draft', 1, '{}', ?, 0, 30.0, 30.0)",
            ("1" * 64,),
        )
        connection.execute(
            "INSERT INTO hc_quest_draft_revisions "
            "(initialization_id, revision, draft_json, draft_hash, recorded_at) "
            "VALUES ('quest_init_constraints', 1, '{}', ?, 30.0)",
            ("1" * 64,),
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO ar_host_capability_snapshots "
                "(snapshot_ref, idempotency_key, request_hash, adapter_kind, "
                "status, capabilities_json, capabilities_hash, reason_code, "
                "observed_at) VALUES ('host_invalid', 'invalid-observation', ?, "
                "'system_probe', 'ready', '{}', ?, "
                "'must_be_null_when_ready', 30.0)",
                ("3" * 64, "2" * 64),
            )
        connection.execute(
            "INSERT INTO ar_host_capability_snapshots "
            "(snapshot_ref, idempotency_key, request_hash, adapter_kind, status, "
            "capabilities_json, capabilities_hash, reason_code, observed_at) "
            "VALUES ('host_current', 'current-observation', ?, 'system_probe', "
            "'ready', '{}', ?, NULL, 30.0)",
            ("3" * 64, "2" * 64),
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO hc_resource_envelopes "
                "(envelope_ref, initialization_id, draft_revision, draft_hash, "
                "host_snapshot_ref, host_snapshot_hash, envelope_json, "
                "envelope_hash, recorded_at) VALUES "
                "('envelope_wrong_revision', 'quest_init_constraints', 2, ?, "
                "'host_current', ?, '{}', ?, 31.0)",
                ("1" * 64, "2" * 64, "3" * 64),
            )
        connection.execute(
            "INSERT INTO hc_resource_envelopes "
            "(envelope_ref, initialization_id, draft_revision, draft_hash, "
            "host_snapshot_ref, host_snapshot_hash, envelope_json, envelope_hash, "
            "recorded_at) VALUES "
            "('envelope_current', 'quest_init_constraints', 1, ?, "
            "'host_current', ?, '{}', ?, 31.0)",
            ("1" * 64, "2" * 64, "3" * 64),
        )
        connection.execute(
            "INSERT INTO hc_intent_drafting_sessions "
            "(session_ref, initialization_id, status, created_at, updated_at) "
            "VALUES ('intent_session_current', 'quest_init_constraints', "
            "'open', 31.0, 31.0)"
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO hc_intent_drafting_turns "
                "(turn_ref, session_ref, ordinal, idempotency_key, request_hash, "
                "basis_revision, basis_hash, user_content, user_content_hash, "
                "assistant_status, created_at) VALUES "
                "('turn_incomplete', 'intent_session_current', 1, 'turn-key-1', ?, "
                "1, ?, 'question', ?, 'completed', 32.0)",
                ("4" * 64, "1" * 64, "5" * 64),
            )
        connection.execute(
            "INSERT INTO hc_intent_drafting_turns "
            "(turn_ref, session_ref, ordinal, idempotency_key, request_hash, "
            "basis_revision, basis_hash, user_content, user_content_hash, "
            "assistant_status, created_at) VALUES "
            "('turn_queued', 'intent_session_current', 1, 'turn-key-2', ?, "
            "1, ?, 'question', ?, 'queued', 32.0)",
            ("4" * 64, "1" * 64, "5" * 64),
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO hc_proposal_generation_attempts "
                "(generation_ref, initialization_id, idempotency_key, request_hash, "
                "route, basis_revision, basis_hash, status, adapter_kind, "
                "attempt_count, created_at, started_at, completed_at) VALUES "
                "('generation_invalid', 'quest_init_constraints', 'generation-key', ?, "
                "'direct', 1, ?, 'succeeded', 'production', 1, 33.0, 33.0, 34.0)",
                ("6" * 64, "1" * 64),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO hc_proposal_generation_attempts "
                "(generation_ref, initialization_id, idempotency_key, request_hash, "
                "route, basis_revision, basis_hash, status, adapter_kind, "
                "attempt_count, created_at) VALUES "
                "('generation_wrong_basis', 'quest_init_constraints', "
                "'generation-wrong-basis-key', ?, 'direct', 2, ?, 'queued', "
                "'production', 0, 33.0)",
                ("6" * 64, "7" * 64),
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO hc_reconciliation_checkpoints "
                "(initialization_id, state, first_missing_step, attempt_count, "
                "reason_code, next_retry_at, updated_at) VALUES "
                "('quest_init_constraints', 'partial', 'question_content', 1, "
                "NULL, NULL, 35.0)"
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO hc_reconciliation_attempts "
                "(attempt_ref, initialization_id, step, attempt_number, outcome, "
                "reason_code, started_at, finished_at) VALUES "
                "('reconcile_invalid', 'quest_init_constraints', 'quest_goal', 1, "
                "'accepted', NULL, 35.0, NULL)"
            )

        connection.commit()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_0003_refuses_to_guess_when_multiple_active_initializations_exist(
    tmp_path: Path,
) -> None:
    database = tmp_path / "duplicate-active-0002.sqlite3"
    _upgrade_to_revision(database, "0002_quest_initialization")
    with sqlite3.connect(database) as connection:
        for index in (1, 2):
            connection.execute(
                "INSERT INTO hc_quest_initializations "
                "(initialization_id, status, draft_revision, draft_json, draft_hash, "
                "proposal_revision, created_at, updated_at) VALUES (?, 'draft', 1, "
                "'{}', ?, 0, 40.0, 40.0)",
                (f"quest_init_duplicate_{index}", str(index) * 64),
            )
        connection.commit()

    with pytest.raises(RuntimeError, match="multiple nonterminal initializations"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == ("0002_quest_initialization",)
        assert connection.execute(
            "SELECT count(*) FROM hc_quest_initializations WHERE status = 'draft'"
        ).fetchone() == (2,)
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(hc_quest_initializations)")
        }
    assert "draft_schema_ref" not in columns


def test_interrupted_0009_restores_literature_identity_and_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "interrupted-0009.sqlite3"
    _upgrade_to_revision(database, "0008_quest_acquisition_session")
    digest = "9" * 64
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO rm_literature_snapshots "
            "(snapshot_ref, request_ref, initialization_id, draft_revision, "
            "draft_hash, scope_hash, run_ref, attempt_ref, fence_ref, result_hash, "
            "execution_receipt_ref, execution_receipt_hash, completion, summary_ref, "
            "summary_hash, summary_object_path, papers_ref, papers_hash, "
            "papers_object_path, fulltexts_ref, fulltexts_hash, fulltexts_object_path, "
            "limitations_json, limitations_hash, web_evidence_json, "
            "web_evidence_hash, snapshot_hash, receipt_ref, receipt_hash, accepted_at) "
            "VALUES ('snapshot_before_0009', 'request_before_0009', "
            "'quest_init_before_0009', 1, ?, ?, 'run_before_0009', "
            "'attempt_before_0009', 'fence_before_0009', ?, "
            "'execution_receipt_before_0009', ?, 'complete', "
            "'summary_before_0009', ?, 'summary/path', 'papers_before_0009', ?, "
            "'papers/path', 'fulltexts_before_0009', ?, 'fulltexts/path', '[]', ?, "
            "'[]', ?, ?, 'literature_receipt_before_0009', ?, 90.0)",
            (digest,) * 11,
        )
        connection.commit()

    original_create_table = Operations.create_table
    failed_once = False

    def fail_after_manual_context(self, table_name, *args, **kwargs):
        nonlocal failed_once
        created = original_create_table(self, table_name, *args, **kwargs)
        if table_name == "hc_manual_question_creations" and not failed_once:
            failed_once = True
            raise OSError("injected 0009 migration interruption")
        return created

    monkeypatch.setattr(Operations, "create_table", fail_after_manual_context)
    with pytest.raises(OSError, match="injected 0009 migration interruption"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == ("0008_quest_acquisition_session",)
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(rm_literature_snapshots)")
        }
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        preserved = connection.execute(
            "SELECT initialization_id, draft_revision, draft_hash "
            "FROM rm_literature_snapshots WHERE snapshot_ref = 'snapshot_before_0009'"
        ).fetchone()
    assert "creation_context_ref" not in columns
    assert "hc_manual_question_creations" not in tables
    assert preserved == ("quest_init_before_0009", 1, digest)

    monkeypatch.setattr(Operations, "create_table", original_create_table)
    upgrade_database(database)
    upgrade_database(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (schema_head(),)
        backfilled = connection.execute(
            "SELECT creation_context_kind, creation_context_ref, quest_ref "
            "FROM rm_literature_snapshots WHERE snapshot_ref = 'snapshot_before_0009'"
        ).fetchone()
        counters = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(human_collaboration_state)"
            )
        }
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        foreign_key_failures = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
    assert backfilled == (
        "quest_initialization",
        "quest_init_before_0009",
        None,
    )
    assert {
        "manual_creation_count",
        "active_manual_creation_count",
        "confirmed_manual_seed_count",
    } <= counters
    assert {
        "hc_manual_question_creations",
        "hc_manual_question_commands",
        "hc_manual_drafting_sessions",
        "hc_manual_drafting_turns",
        "hc_manual_deepfetch_requests",
        "rm_manual_question_contents",
        "rg_manual_questions",
    } <= tables
    assert foreign_key_failures == []
    assert integrity == ("ok",)


def test_0009_preserves_multiple_historical_root_snapshots_per_quest(
    tmp_path: Path,
) -> None:
    database = tmp_path / "historical-root-snapshots-0009.sqlite3"
    _upgrade_to_revision(database, "0008_quest_acquisition_session")
    columns = (
        "snapshot_ref, request_ref, initialization_id, draft_revision, "
        "draft_hash, scope_hash, run_ref, attempt_ref, fence_ref, result_hash, "
        "execution_receipt_ref, execution_receipt_hash, completion, summary_ref, "
        "summary_hash, summary_object_path, papers_ref, papers_hash, "
        "papers_object_path, fulltexts_ref, fulltexts_hash, fulltexts_object_path, "
        "limitations_json, limitations_hash, web_evidence_json, "
        "web_evidence_hash, snapshot_hash, receipt_ref, receipt_hash, accepted_at"
    )
    with sqlite3.connect(database) as connection:
        for revision, digest in ((1, "8" * 64), (2, "9" * 64)):
            suffix = str(revision)
            connection.execute(
                f"INSERT INTO rm_literature_snapshots ({columns}) VALUES ("
                ":snapshot_ref, :request_ref, :initialization_id, :draft_revision, "
                ":draft_hash, :scope_hash, :run_ref, :attempt_ref, :fence_ref, "
                ":result_hash, :execution_receipt_ref, :execution_receipt_hash, "
                ":completion, :summary_ref, :summary_hash, :summary_object_path, "
                ":papers_ref, :papers_hash, :papers_object_path, :fulltexts_ref, "
                ":fulltexts_hash, :fulltexts_object_path, :limitations_json, "
                ":limitations_hash, :web_evidence_json, :web_evidence_hash, "
                ":snapshot_hash, :receipt_ref, :receipt_hash, :accepted_at)",
                {
                    "snapshot_ref": f"historical_snapshot_{suffix}",
                    "request_ref": f"historical_request_{suffix}",
                    "initialization_id": "quest_init_historical_snapshots",
                    "draft_revision": revision,
                    "draft_hash": digest,
                    "scope_hash": digest,
                    "run_ref": f"historical_run_{suffix}",
                    "attempt_ref": f"historical_attempt_{suffix}",
                    "fence_ref": f"historical_fence_{suffix}",
                    "result_hash": digest,
                    "execution_receipt_ref": f"historical_execution_{suffix}",
                    "execution_receipt_hash": digest,
                    "completion": "complete",
                    "summary_ref": f"historical_summary_{suffix}",
                    "summary_hash": digest,
                    "summary_object_path": f"summary/{suffix}",
                    "papers_ref": f"historical_papers_{suffix}",
                    "papers_hash": digest,
                    "papers_object_path": f"papers/{suffix}",
                    "fulltexts_ref": f"historical_fulltexts_{suffix}",
                    "fulltexts_hash": digest,
                    "fulltexts_object_path": f"fulltexts/{suffix}",
                    "limitations_json": "[]",
                    "limitations_hash": digest,
                    "web_evidence_json": "[]",
                    "web_evidence_hash": digest,
                    "snapshot_hash": digest,
                    "receipt_ref": f"historical_receipt_{suffix}",
                    "receipt_hash": digest,
                    "accepted_at": 90.0 + revision,
                },
            )
        connection.commit()

    upgrade_database(database)

    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT creation_context_kind, creation_context_ref, draft_revision "
            "FROM rm_literature_snapshots ORDER BY draft_revision"
        ).fetchall()
        context_index = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND "
            "name = 'uq_rm_literature_snapshot_context'"
        ).fetchone()
    assert rows == [
        ("quest_initialization", "quest_init_historical_snapshots", 1),
        ("quest_initialization", "quest_init_historical_snapshots", 2),
    ]
    assert context_index is not None
    assert (
        "WHERE creation_context_kind = 'manual_question_creation'" in (context_index[0])
    )
