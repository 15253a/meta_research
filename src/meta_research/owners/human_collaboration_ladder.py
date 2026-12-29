from __future__ import annotations

import json
import re
import threading
import time
from typing import Callable, Protocol, cast

from sqlalchemy import text

from meta_research.companion import (
    DEFAULT_SIDE_THREAD_INITIALIZER,
    SideThreadInitializer,
)
from meta_research.companion_writing import default_writing_output_directory

from meta_research.human_guidance import GUIDANCE_DOCUMENT_MAX_BYTES
from meta_research.control_contract import validate_control_payload
from meta_research.database import Database
from meta_research.execution_ledgers import (
    clamp_all_retry_deadlines_on_startup,
    clamp_retry_deadline,
    companion_retry_config,
)
from meta_research.feed import DurableFeed
from meta_research.owners.common import (
    AcceptanceReceipt,
    OwnerConflict,
    canonical_hash,
    canonical_json,
    decoded_object,
    new_ref,
)
from meta_research.owners.secret_detection import contains_secret
from meta_research.quest_drafting import (
    DraftingUnavailable,
    INTENT_MESSAGE_MAX_LENGTH,
    INTENT_REPLY_MAX_LENGTH,
    IntentDraftingProvider,
    IntentTurnRequest,
)
from meta_research.runtime_protection import (
    RuntimeBoundary,
    RuntimeEffectIdentity,
    RuntimeProtection,
    RuntimeProtectionUnavailable,
    record_runtime_boundary,
)


HC_OWNER = "human_collaboration"
GUIDANCE_RECEIPT_SCHEMA = "meta-research/soft-constraint-receipt/v1"
COMMAND_CONFIRMATION_SCHEMA = "meta-research/human-confirmation-receipt/v1"
AUTHORIZATION_RECEIPT_SCHEMA = "meta-research/capability-authorization-receipt/v1"

BROAD_RESEARCH_POLICY = {
    "schema_ref": "meta-research/trusted-local-quest-policy/v1",
    "ordinary_reversible_local_research": (
        "allowed_without_additional_confirmation"
    ),
    "requires_new_confirmation": [
        "scope_expansion",
        "external_publish_or_send",
        "irreversible_operation",
        "delete_or_destruct_user_data",
        "high_risk_operation",
    ],
    "exclusions": [
        "scope_expansion",
        "external_effect",
        "irreversible_effect",
        "destructive_effect",
        "high_risk_effect",
    ],
}
LEGACY_BROAD_RESEARCH_POLICY = {
    **BROAD_RESEARCH_POLICY,
    "schema_ref": "meta-research/trusted-local-broad/v1",
    "basis_kind": "legacy_implicit_quest_confirmation_policy",
}

_HARD_COMMAND_KINDS = {
    "scope_expansion",
    "external_publish",
    "external_send",
    "irreversible_operation",
    "delete_user_data",
    "high_risk_operation",
    "capability_expansion",
    "capability_authorization",
    "research_control",
}
_MAX_PENDING_COMPANION_TURNS = 64
_SNAPSHOT_COMPANION_TURN_LIMIT = 100
_SIDE_PARENT_RECENT_TURNS = 6
_SIDE_EXCERPT_MAX_CHARS = 600
_AUTH_FAILURE_REASON_CODES = frozenset({
    "authentication_failed",
    "authorization_denied",
    "content_model_credential_unavailable",
    "content_model_credential_scope_denied",
    "writing_credential_not_saved",
})
COMPANION_CONTEXT_MAX_BYTES = 256 * 1024


def _session_title(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise OwnerConflict("companion_session_title_invalid")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > 160:
        raise OwnerConflict("companion_session_title_invalid")
    _reject_secret_content(cleaned)
    return cleaned


def _default_writing_title(writing_request: dict[str, object] | None) -> str:
    doc_type = (
        writing_request.get("document_type")
        if isinstance(writing_request, dict)
        else None
    )
    if doc_type == "paper":
        return "论文写作"
    if doc_type == "presentation":
        return "演示文稿"
    return "研究报告"


def _decode_writing_config(raw: object) -> dict[str, object] | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        decoded = decoded_object(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    return decoded if isinstance(decoded, dict) else None


def _bounded_excerpt(value: object, limit: int = _SIDE_EXCERPT_MAX_CHARS) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(value.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 1)] + "…"


def _flatten_turns_to_messages(
    scope_ref: str,
    turns: list[dict[str, object]],
    *,
    session_kind_by_ref: dict[str, str] | None = None,
) -> list[dict[str, object]]:
    messages: list[dict[str, object]] = []
    for turn in turns:
        interaction_ref = cast(str, turn["interaction_ref"])
        session_ref = cast(str | None, turn.get("session_ref"))
        context_projection = (
            {}
            if "view_context" not in turn
            else {"view_context": turn["view_context"]}
        )
        native_projection = {
            name: turn[name]
            for name in ("native_session_generation", "native_session_ref")
        }
        session_projection: dict[str, object] = {}
        if session_ref is not None:
            session_projection["session_ref"] = session_ref
            if session_kind_by_ref and session_ref in session_kind_by_ref:
                session_projection["session_kind"] = session_kind_by_ref[session_ref]
        messages.append(
            {
                "message_ref": f"{interaction_ref}:user",
                "scope_ref": scope_ref,
                "ordinal": turn["ordinal"],
                "role": "user",
                "content": turn["message"],
                **(
                    {}
                    if "display_message" not in turn
                    else {"display_message": turn["display_message"]}
                ),
                "status": "completed",
                "created_at": turn["created_at"],
                **context_projection,
                **native_projection,
                **session_projection,
            }
        )
        assistant_status = cast(str, turn["assistant_status"])
        messages.append(
            {
                "message_ref": f"{interaction_ref}:assistant",
                "scope_ref": scope_ref,
                "ordinal": turn["ordinal"],
                "role": "assistant",
                "content": turn["assistant_content"] or "",
                "status": assistant_status,
                "created_at": turn["updated_at"],
                "reason": turn["reason"],
                **context_projection,
                **native_projection,
                **session_projection,
            }
        )
    return messages


class ExternalRootTaskScopeOwner(Protocol):
    def register_external_root_task_scope(
        self,
        *,
        root_kind: str,
        root_runtime_scope: dict[str, object],
    ) -> dict[str, object]: ...

    def complete_external_root_task_scope(
        self,
        *,
        root_kind: str,
        root_runtime_scope: dict[str, object],
    ) -> dict[str, object]: ...


def _companion_operation_ref(interaction_ref: str) -> str:
    """Return the logical provider job shared by every recovery Attempt."""

    return interaction_ref


def _companion_continuation_job_ref(
    interaction_ref: str, control_revision: int
) -> str:
    """Derive one durable provider operation after an exact Owner resume."""

    return "companion_continuation_" + canonical_hash(
        {
            "interaction_ref": interaction_ref,
            "control_revision": control_revision,
        }
    )


def _companion_runtime_effect(
    *,
    scope_ref: str,
    interaction_ref: str,
    attempt_count: int,
    job_ref: str,
) -> RuntimeEffectIdentity:
    reconciling = attempt_count > 1
    return RuntimeEffectIdentity(
        responsibility_ref=(
            "companion_reconciliation_"
            if reconciling
            else "companion_responsibility_"
        )
        + canonical_hash(
            {
                "scope_ref": scope_ref,
                "interaction_ref": interaction_ref,
                "attempt_count": attempt_count,
                "job_ref": job_ref,
            }
        ),
        owner_scope="human_collaboration",
        root_run_ref=scope_ref,
        attempt_ref=f"companion_attempt_{attempt_count}",
        fence_ref="companion_fence_"
        + canonical_hash(
            {
                "scope_ref": scope_ref,
                "interaction_ref": interaction_ref,
                "attempt_count": attempt_count,
                "job_ref": job_ref,
            }
        ),
        operation_ref=job_ref,
        effect_kind=(
            "runtime_reconciliation" if reconciling else "drafting_claim"
        ),
    )


def _companion_provider_outcome_unknown(reason_code: str) -> bool:
    return reason_code in {
        "codex_cli_io_unavailable",
        "codex_cli_stopped",
        "codex_job_outcome_unknown",
        "codex_operation_reconciliation_pending",
        "companion_provider_outcome_unknown",
        "provider_outcome_unknown",
    }


def broad_research_target_assertion(
    *,
    initialization_id: str,
    draft: dict[str, object],
    resource_envelope: dict[str, object] | None,
) -> dict[str, object]:
    """Build the exact HC-owned policy assertion shown before confirmation."""

    return _broad_research_target_assertion(
        initialization_id=initialization_id,
        draft=draft,
        resource_envelope=resource_envelope,
        policy_template=BROAD_RESEARCH_POLICY,
        basis_kind="explicit_confirmation_preview",
    )


def legacy_broad_research_target_assertion(
    *,
    initialization_id: str,
    draft: dict[str, object],
    resource_envelope: dict[str, object] | None,
) -> dict[str, object]:
    """Represent the broad policy already implicit in pre-0009 confirmations."""

    return _broad_research_target_assertion(
        initialization_id=initialization_id,
        draft=draft,
        resource_envelope=resource_envelope,
        policy_template=LEGACY_BROAD_RESEARCH_POLICY,
        basis_kind="legacy_implicit_quest_confirmation_policy",
    )


def _broad_research_target_assertion(
    *,
    initialization_id: str,
    draft: dict[str, object],
    resource_envelope: dict[str, object] | None,
    policy_template: dict[str, object],
    basis_kind: str,
) -> dict[str, object]:

    envelope_binding = {
        "resource_envelope_ref": draft.get("resource_envelope_ref"),
        "resource_envelope_hash": draft.get("resource_envelope_hash"),
        "time_budget": draft.get("time_budget"),
        "hard_ceiling": (
            resource_envelope.get("hard_ceiling")
            if resource_envelope is not None
            else None
        ),
    }
    policy = {**policy_template, "resource_envelope": envelope_binding}
    assertion = {
        "owner": HC_OWNER,
        "operation": "issue_broad_research_authorization",
        "may_change": ["quest_capability_authorization"],
        "will_not_change": [
            "quest_identity",
            "owner_acceptances",
            "runtime_binding",
            "resource_hard_ceiling",
        ],
        "preconditions": [
            "exact_human_confirmation",
            "exact_quest_receipt",
        ],
        "risks": ["authorization_remains_missing_if_independent_commit_fails"],
        "stale_if": [
            "quest_draft_revision_changes",
            "default_policy_changes",
            "resource_hard_ceiling_changes",
        ],
        "bindings": {
            "initialization_id": initialization_id,
            "basis_kind": basis_kind,
            "policy": policy,
            "policy_hash": canonical_hash(policy),
            **envelope_binding,
        },
    }
    return {**assertion, "target_hash": canonical_hash(assertion)}


class SQLiteHumanCollaborationLadder:
    """HC's durable interaction ladder behind its single public Interface."""

    def __init__(
        self,
        database: Database,
        feed: DurableFeed,
        drafting_provider: IntentDraftingProvider,
        context_resolver: Callable[
            [str, dict[str, object] | None], dict[str, object]
        ]
        | None = None,
        control_preview_resolver: Callable[
            [str, dict[str, object]],
            tuple[list[dict[str, object]], dict[str, int]],
        ]
        | None = None,
        runtime_protection: RuntimeProtection | None = None,
        agent_runtime: ExternalRootTaskScopeOwner | None = None,
        rg_overview_builder: Callable[..., dict[str, object]] | None = None,
        side_thread_initializer: SideThreadInitializer | None = None,
        deliverables_lister: Callable[[str, str], list[str]] | None = None,
    ) -> None:
        self._database = database
        self._feed = feed
        self._drafting_provider = drafting_provider
        self._context_resolver = context_resolver
        self._control_preview_resolver = control_preview_resolver
        self._runtime_protection = runtime_protection
        self._agent_runtime = agent_runtime
        self._rg_overview_builder = rg_overview_builder
        self._side_thread_initializer: SideThreadInitializer = (
            side_thread_initializer or DEFAULT_SIDE_THREAD_INITIALIZER
        )
        self._deliverables_lister = deliverables_lister
        self._in_flight_lock = threading.Lock()
        self._in_flight_interactions: set[str] = set()
        self._in_flight_sessions: set[str] = set()
        with self._database.write() as connection:
            recovered = connection.execute(
                text(
                    "UPDATE hc_companion_turns SET assistant_status = 'queued', "
                    "updated_at = :now WHERE assistant_status = 'processing' "
                    "AND NOT EXISTS (SELECT 1 FROM ar_run_controls AS controls "
                    "WHERE controls.run_ref = hc_companion_turns.interaction_ref "
                    "AND controls.run_kind = 'companion' AND controls.status IN "
                    "('running', 'suspended', 'completed') AND "
                    "controls.attempt_generation = "
                    "hc_companion_turns.attempt_count)"
                ),
                {"now": time.time()},
            )
            if recovered.rowcount:
                connection.execute(
                    text(
                        "UPDATE human_collaboration_state SET "
                        "pending_companion_turn_count = (SELECT COUNT(*) FROM "
                        "hc_companion_turns WHERE assistant_status = 'queued'), "
                        "revision = revision + 1 WHERE "
                        "singleton = 'owner'"
                    )
                )
                self._feed.record(
                    connection,
                    "human_collaboration.companion_turns_recovered",
                    {"recovered_turn_count": int(recovered.rowcount)},
                )
            comp_cols = {
                str(r[1])
                for r in connection.execute(text("PRAGMA table_info(hc_companion_turns)")).all()
            }
            self._has_turn_retry_columns = "next_retry_at" in comp_cols
            clamp_all_retry_deadlines_on_startup(connection)


    def ensure_companion_session(
        self,
        scope_ref: str,
        *,
        native_session_ref: str | None = None,
    ) -> bool:
        """Create the one durable Companion identity for an accepted Quest."""

        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        if not scope_ref.startswith("quest:"):
            raise OwnerConflict("companion_quest_scope_required")
        if native_session_ref is not None:
            native_session_ref = _text(
                native_session_ref,
                "companion_native_session_invalid",
                256,
            )
        with self._database.write() as connection:
            session_ref, created = self._ensure_companion_session_row(
                connection,
                scope_ref,
                native_session_ref=native_session_ref,
            )
            if not created:
                return False
            connection.execute(
                text(
                    "UPDATE human_collaboration_state SET revision = revision + 1, "
                    "companion_session_count = companion_session_count + 1 WHERE "
                    "singleton = 'owner'"
                )
            )
            self._feed.record(
                connection,
                "human_collaboration.companion_session_prepared",
                {"scope_ref": scope_ref, "session_ref": session_ref},
            )
        return True

    def _insert_companion_session_row(
        self,
        connection,
        scope_ref: str,
        *,
        session_ref: str | None = None,
        native_session_ref: str | None = None,
        session_kind: str = "assistant",
        title: str | None = None,
        is_primary: bool = False,
        parent_session_ref: str | None = None,
        writing_config: dict[str, object] | None = None,
    ) -> str:
        resolved_ref = session_ref or new_ref("companion_session")
        now = time.time()
        connection.execute(
            text(
                "INSERT INTO hc_companion_sessions (session_ref, scope_ref, "
                "native_session_ref, status, created_at, updated_at, "
                "session_kind, title, is_primary, parent_session_ref, "
                "forked_from_session_ref, writing_config_json) VALUES "
                "(:session_ref, :scope_ref, :native_session_ref, 'open', :now, "
                ":now, :session_kind, :title, :is_primary, :parent_session_ref, "
                "NULL, :writing_config_json)"
            ),
            {
                "session_ref": resolved_ref,
                "scope_ref": scope_ref,
                "native_session_ref": native_session_ref,
                "now": now,
                "session_kind": session_kind,
                "title": title,
                "is_primary": 1 if is_primary else 0,
                "parent_session_ref": parent_session_ref,
                "writing_config_json": (
                    None if writing_config is None else canonical_json(writing_config)
                ),
            },
        )
        connection.execute(
            text(
                "INSERT INTO hc_companion_native_sessions "
                "(session_ref,generation,native_session_ref,created_at) "
                "VALUES (:session_ref,1,:native_session_ref,:now)"
            ),
            {
                "session_ref": resolved_ref,
                "native_session_ref": native_session_ref,
                "now": now,
            },
        )
        return resolved_ref

    def _primary_session_row(self, connection, scope_ref: str):
        row = connection.execute(
            text(
                "SELECT * FROM hc_companion_sessions WHERE scope_ref = :scope_ref "
                "AND is_primary = 1 AND status = 'open' LIMIT 1"
            ),
            {"scope_ref": scope_ref},
        ).first()
        if row is not None:
            return row
        return connection.execute(
            text(
                "SELECT * FROM hc_companion_sessions WHERE scope_ref = :scope_ref "
                "AND session_kind = 'assistant' AND status = 'open' "
                "ORDER BY created_at ASC, session_ref ASC LIMIT 1"
            ),
            {"scope_ref": scope_ref},
        ).first()

    def _ensure_companion_session_row(
        self,
        connection,
        scope_ref: str,
        *,
        native_session_ref: str | None = None,
    ) -> tuple[str, bool]:
        session = self._primary_session_row(connection, scope_ref)
        if session is not None:
            return str(session.session_ref), False
        session_ref = self._insert_companion_session_row(
            connection,
            scope_ref,
            native_session_ref=native_session_ref,
            session_kind="assistant",
            title="主研究助手",
            is_primary=True,
        )
        return session_ref, True

    def _build_session_summary(
        self,
        connection,
        session_row,
        *,
        include_active_side: bool = True,
    ) -> dict[str, object]:
        session_ref = str(session_row.session_ref)
        counts = connection.execute(
            text(
                "SELECT COUNT(*) AS total_turns, "
                "COALESCE(SUM(CASE WHEN assistant_status IN ('queued', 'processing') THEN 1 ELSE 0 END), 0) AS active_turns "
                "FROM hc_companion_turns WHERE session_ref = :session_ref"
            ),
            {"session_ref": session_ref},
        ).one()
        latest = connection.execute(
            text(
                "SELECT assistant_status, reason_code, assistant_content "
                "FROM hc_companion_turns WHERE session_ref = :session_ref "
                "ORDER BY ordinal DESC LIMIT 1"
            ),
            {"session_ref": session_ref},
        ).first()
        total_turns = int(counts.total_turns)
        active_turns = int(counts.active_turns)
        is_busy = active_turns > 0
        last_error_code = (
            str(latest.reason_code)
            if latest is not None and latest.reason_code is not None
            else None
        )
        has_auth_error = bool(
            last_error_code in _AUTH_FAILURE_REASON_CODES
            or (
                latest is not None
                and latest.assistant_status == "failed"
                and last_error_code is not None
                and ("auth" in last_error_code.lower() or "credential" in last_error_code.lower())
            )
        )
        active_side_summary: dict[str, object] | None = None
        if include_active_side and session_row.session_kind == "writing" and session_row.status == "open":
            side_row = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions "
                    "WHERE parent_session_ref = :parent_ref "
                    "AND session_kind = 'side' AND status = 'open' LIMIT 1"
                ),
                {"parent_ref": session_ref},
            ).first()
            if side_row is not None:
                active_side_summary = self._build_session_summary(
                    connection,
                    side_row,
                    include_active_side=False,
                )
        writing_snapshot_summary = self._build_writing_snapshot_summary(
            connection, session_row
        )
        return {
            "session_ref": session_ref,
            "scope_ref": str(session_row.scope_ref),
            "session_kind": str(session_row.session_kind),
            "title": session_row.title,
            "status": str(session_row.status),
            "is_primary": bool(session_row.is_primary),
            "parent_session_ref": session_row.parent_session_ref,
            "forked_from_session_ref": session_row.forked_from_session_ref,
            "native_session_generation": int(session_row.native_session_generation),
            "native_session_ref": session_row.native_session_ref,
            "is_busy": is_busy,
            "active_turn_count": active_turns,
            "turn_count": total_turns,
            "message_count": total_turns * 2,
            "can_start_new_session": not is_busy,
            "switch_block_reason": "companion_session_busy" if is_busy else None,
            "writing_config": _decode_writing_config(session_row.writing_config_json),
            "writing_snapshot": writing_snapshot_summary,
            "has_auth_error": has_auth_error,
            "last_error_code": last_error_code,
            "active_side_session": active_side_summary,
            "created_at": float(session_row.created_at),
            "updated_at": float(session_row.updated_at),
        }

    def _load_writing_snapshot_manifest(
        self, connection, snapshot_ref: str | None
    ) -> dict[str, object] | None:
        if not isinstance(snapshot_ref, str) or not snapshot_ref:
            return None
        row = connection.execute(
            text(
                "SELECT manifest_json FROM hc_writing_snapshots "
                "WHERE snapshot_ref = :snapshot_ref LIMIT 1"
            ),
            {"snapshot_ref": snapshot_ref},
        ).first()
        if row is None or not row.manifest_json:
            return None
        try:
            parsed = json.loads(row.manifest_json)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def _build_writing_snapshot_summary(
        self, connection, session_row
    ) -> dict[str, object] | None:
        from meta_research.companion_writing import summarize_writing_snapshot

        active_ref = getattr(session_row, "writing_snapshot_ref", None)
        delivered_ref = getattr(session_row, "writing_snapshot_delivered_ref", None)
        if session_row.session_kind == "side" and session_row.parent_session_ref:
            parent_row = connection.execute(
                text(
                    "SELECT writing_snapshot_ref FROM hc_companion_sessions "
                    "WHERE session_ref = :parent_ref LIMIT 1"
                ),
                {"parent_ref": session_row.parent_session_ref},
            ).first()
            active_ref = None if parent_row is None else parent_row.writing_snapshot_ref
        manifest = self._load_writing_snapshot_manifest(connection, active_ref)
        if manifest is None:
            return None
        has_pending = bool(
            isinstance(active_ref, str)
            and active_ref
            and delivered_ref != active_ref
        )
        return summarize_writing_snapshot(manifest, has_pending_refresh=has_pending)

    def _insert_writing_snapshot_row(
        self, connection, session_ref: str, prepared_snapshot, now: float
    ) -> None:
        connection.execute(
            text(
                "INSERT INTO hc_writing_snapshots ("
                "snapshot_ref, quest_ref, session_ref, observed_at, goal_revision_ref, "
                "availability, manifest_json, protected_asset_refs_json, protected_paths_json, created_at"
                ") VALUES ("
                ":snapshot_ref, :quest_ref, :session_ref, :observed_at, :goal_revision_ref, "
                ":availability, :manifest_json, :protected_asset_refs_json, :protected_paths_json, :created_at"
                ")"
            ),
            {
                "snapshot_ref": prepared_snapshot.snapshot_ref,
                "quest_ref": prepared_snapshot.quest_ref,
                "session_ref": session_ref,
                "observed_at": prepared_snapshot.observed_at,
                "goal_revision_ref": prepared_snapshot.goal_revision_ref,
                "availability": prepared_snapshot.availability,
                "manifest_json": canonical_json(prepared_snapshot.manifest),
                "protected_asset_refs_json": canonical_json(list(prepared_snapshot.protected_asset_refs)),
                "protected_paths_json": canonical_json(list(prepared_snapshot.protected_paths)),
                "created_at": now,
            },
        )

    def _prune_unreferenced_writing_snapshots(self, connection) -> None:
        connection.execute(
            text(
                "DELETE FROM hc_writing_snapshots "
                "WHERE NOT EXISTS ("
                "  SELECT 1 FROM hc_companion_sessions s "
                "  WHERE s.writing_snapshot_ref = hc_writing_snapshots.snapshot_ref "
                "     OR s.writing_snapshot_delivered_ref = hc_writing_snapshots.snapshot_ref"
                ")"
            )
        )

    def is_asset_locked_in_writing_snapshot(
        self,
        *,
        session_ref: str,
        quest_ref: str,
        version_ref: str,
    ) -> bool:
        if not session_ref or not quest_ref or not version_ref:
            return False
        with self._database.read() as connection:
            sess = connection.execute(
                text(
                    "SELECT session_ref, session_kind, status, parent_session_ref, writing_snapshot_ref "
                    "FROM hc_companion_sessions WHERE session_ref = :session_ref LIMIT 1"
                ),
                {"session_ref": session_ref},
            ).first()
            if sess is None or sess.status != "open":
                return False
            snap_ref = sess.writing_snapshot_ref
            if sess.session_kind == "side":
                if not sess.parent_session_ref:
                    return False
                parent = connection.execute(
                    text(
                        "SELECT status, writing_snapshot_ref FROM hc_companion_sessions "
                        "WHERE session_ref = :parent_ref LIMIT 1"
                    ),
                    {"parent_ref": sess.parent_session_ref},
                ).first()
                if parent is None or parent.status != "open":
                    return False
                snap_ref = parent.writing_snapshot_ref
            if not snap_ref:
                return False
            matched = connection.execute(
                text(
                    "SELECT 1 FROM hc_writing_snapshots snap "
                    "WHERE snap.snapshot_ref = :snap_ref AND snap.quest_ref = :quest_ref "
                    "AND EXISTS ("
                    "  SELECT 1 FROM json_each(snap.protected_asset_refs_json) j "
                    "  WHERE j.value = :version_ref"
                    ") LIMIT 1"
                ),
                {
                    "snap_ref": snap_ref,
                    "quest_ref": quest_ref,
                    "version_ref": version_ref,
                },
            ).first()
            return matched is not None

    def refresh_writing_session_snapshot(
        self,
        scope_ref: str,
        session_ref: str,
        idempotency_key: str,
        *,
        prepare_refresh,
    ) -> dict[str, object]:
        """Atomically recapture a single writing session's T0 snapshot without disturbing sibling sessions."""
        from meta_research.companion_writing import (
            diff_writing_snapshots,
            summarize_writing_snapshot,
        )

        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        if not scope_ref.startswith("quest:"):
            raise OwnerConflict("writing_quest_required")
        quest_ref = scope_ref.removeprefix("quest:")
        session_ref = _text(session_ref, "companion_session_invalid", 64)
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {
                "command": "refresh_writing_session_snapshot",
                "scope_ref": scope_ref,
                "session_ref": session_ref,
            }
        )

        with self._database.read() as connection:
            replay_snap_ref = _collaboration_command(
                connection,
                idempotency_key,
                "companion_writing_snapshot_refresh",
                command_hash,
            )
            if replay_snap_ref is not None:
                sess_row = connection.execute(
                    text(
                        "SELECT * FROM hc_companion_sessions "
                        "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                    ),
                    {"session_ref": session_ref, "scope_ref": scope_ref},
                ).first()
                if sess_row is None:
                    raise OwnerConflict("companion_session_not_found")
                summary = self._build_session_summary(connection, sess_row)
                replayed_manifest = self._load_writing_snapshot_manifest(connection, replay_snap_ref)
                snap_summary = (
                    summarize_writing_snapshot(
                        replayed_manifest,
                        has_pending_refresh=(sess_row.writing_snapshot_delivered_ref != replay_snap_ref),
                    )
                    if replayed_manifest is not None
                    else (summary.get("writing_snapshot") or {"snapshot_ref": replay_snap_ref})
                )
                return {
                    "session": summary,
                    "snapshot": snap_summary,
                    "previous_snapshot_ref": None,
                    "delta": None,
                    "refreshed": True,
                    "replayed": True,
                }
            sess_row = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions "
                    "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                ),
                {"session_ref": session_ref, "scope_ref": scope_ref},
            ).first()
            if sess_row is None:
                raise OwnerConflict("companion_session_not_found")
            if sess_row.session_kind != "writing":
                raise OwnerConflict("writing_snapshot_requires_writing_session")
            if sess_row.status != "open":
                raise OwnerConflict("companion_session_closed")
            if not sess_row.writing_snapshot_ref:
                raise OwnerConflict("writing_snapshot_not_initialized")
            pending = int(
                connection.execute(
                    text(
                        "SELECT COUNT(*) FROM hc_companion_turns "
                        "WHERE session_ref = :session_ref "
                        "AND assistant_status IN ('queued', 'processing')"
                    ),
                    {"session_ref": session_ref},
                ).scalar_one()
            )
            if pending:
                raise OwnerConflict("companion_session_busy")
            expected_snapshot_ref = str(sess_row.writing_snapshot_ref)
            prev_manifest_preview = self._load_writing_snapshot_manifest(
                connection, expected_snapshot_ref
            )
            existing_cfg = _decode_writing_config(sess_row.writing_config_json) or {}

        existing_materials = (
            list(existing_cfg.get("materials"))
            if isinstance(existing_cfg.get("materials"), list)
            else []
        )
        question_ref = (
            str(prev_manifest_preview["question_ref"])
            if isinstance(prev_manifest_preview, dict)
            and isinstance(prev_manifest_preview.get("question_ref"), str)
            and prev_manifest_preview["question_ref"]
            else None
        )
        prepared_snapshot = prepare_refresh(quest_ref, existing_materials, question_ref)

        with self._database.fenced_write() as connection:
            replay_snap_ref = _collaboration_command(
                connection,
                idempotency_key,
                "companion_writing_snapshot_refresh",
                command_hash,
            )
            if replay_snap_ref is not None:
                sess_row = connection.execute(
                    text(
                        "SELECT * FROM hc_companion_sessions "
                        "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                    ),
                    {"session_ref": session_ref, "scope_ref": scope_ref},
                ).one()
                summary = self._build_session_summary(connection, sess_row)
                replayed_manifest = self._load_writing_snapshot_manifest(connection, replay_snap_ref)
                snap_summary = (
                    summarize_writing_snapshot(
                        replayed_manifest,
                        has_pending_refresh=(sess_row.writing_snapshot_delivered_ref != replay_snap_ref),
                    )
                    if replayed_manifest is not None
                    else (summary.get("writing_snapshot") or {"snapshot_ref": replay_snap_ref})
                )
                return {
                    "session": summary,
                    "snapshot": snap_summary,
                    "previous_snapshot_ref": None,
                    "delta": None,
                    "refreshed": True,
                    "replayed": True,
                }
            sess_row = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions "
                    "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                ),
                {"session_ref": session_ref, "scope_ref": scope_ref},
            ).first()
            if sess_row is None:
                raise OwnerConflict("companion_session_not_found")
            if sess_row.session_kind != "writing":
                raise OwnerConflict("writing_snapshot_requires_writing_session")
            if sess_row.status != "open":
                raise OwnerConflict("companion_session_closed")
            if not sess_row.writing_snapshot_ref:
                raise OwnerConflict("writing_snapshot_not_initialized")
            pending = int(
                connection.execute(
                    text(
                        "SELECT COUNT(*) FROM hc_companion_turns "
                        "WHERE session_ref = :session_ref "
                        "AND assistant_status IN ('queued', 'processing')"
                    ),
                    {"session_ref": session_ref},
                ).scalar_one()
            )
            if pending:
                raise OwnerConflict("companion_session_busy")
            prev_ref = str(sess_row.writing_snapshot_ref)
            if prev_ref != expected_snapshot_ref:
                raise OwnerConflict("writing_snapshot_stale")
            prev_manifest = self._load_writing_snapshot_manifest(connection, prev_ref)
            delta = diff_writing_snapshots(
                prev_manifest,
                prepared_snapshot.manifest,
                removed_locked_materials=prepared_snapshot.removed_locked_materials,
            )
            now = time.time()
            self._insert_writing_snapshot_row(connection, session_ref, prepared_snapshot, now)
            updated_cfg = dict(_decode_writing_config(sess_row.writing_config_json) or {})
            updated_cfg["basis_observed_at"] = prepared_snapshot.observed_at
            updated_cfg["snapshot_ref"] = prepared_snapshot.snapshot_ref
            if prepared_snapshot.removed_locked_materials:
                updated_cfg["materials"] = [
                    {"version_ref": m["version_ref"], "role": m["role"]}
                    for m in (prepared_snapshot.manifest.get("locked_materials") or ())
                    if isinstance(m, dict) and m.get("version_ref")
                ]
            connection.execute(
                text(
                    "UPDATE hc_companion_sessions "
                    "SET writing_snapshot_ref = :snap_ref, "
                    "writing_config_json = :cfg, updated_at = :now "
                    "WHERE session_ref = :session_ref"
                ),
                {
                    "snap_ref": prepared_snapshot.snapshot_ref,
                    "cfg": canonical_json(updated_cfg),
                    "now": now,
                    "session_ref": session_ref,
                },
            )
            _record_collaboration_command(
                connection,
                idempotency_key,
                "companion_writing_snapshot_refresh",
                command_hash,
                prepared_snapshot.snapshot_ref,
            )
            connection.execute(
                text(
                    "UPDATE human_collaboration_state SET revision = revision + 1 "
                    "WHERE singleton = 'owner'"
                )
            )
            self._feed.record(
                connection,
                "human_collaboration.companion_writing_snapshot_refreshed",
                {
                    "scope_ref": scope_ref,
                    "session_ref": session_ref,
                    "snapshot_ref": prepared_snapshot.snapshot_ref,
                    "previous_snapshot_ref": prev_ref,
                    "observed_at": prepared_snapshot.observed_at,
                },
            )
            self._prune_unreferenced_writing_snapshots(connection)
            updated_row = connection.execute(
                text("SELECT * FROM hc_companion_sessions WHERE session_ref = :session_ref"),
                {"session_ref": session_ref},
            ).one()
            summary = self._build_session_summary(connection, updated_row)
            return {
                "session": summary,
                "snapshot": summary["writing_snapshot"],
                "previous_snapshot_ref": prev_ref,
                "delta": delta,
                "refreshed": True,
                "replayed": False,
            }

    def create_companion_session(
        self,
        scope_ref: str,
        idempotency_key: str,
        *,
        session_kind: str = "assistant",
        title: str | None = None,
    ) -> dict[str, object]:
        """Create an independent assistant or writing session without blocking sibling sessions."""
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        _idempotency_key(idempotency_key)
        if session_kind not in {"assistant", "writing"}:
            raise OwnerConflict("companion_session_kind_invalid")
        if session_kind == "writing" and not scope_ref.startswith("quest:"):
            raise OwnerConflict("writing_quest_required")
        clean_title = _session_title(title)
        command_hash = canonical_hash(
            {
                "command": "create_companion_session",
                "scope_ref": scope_ref,
                "session_kind": session_kind,
                "title": clean_title,
            }
        )
        with self._database.fenced_write() as connection:
            existing_ref = _collaboration_command(
                connection,
                idempotency_key,
                "companion_session_create",
                command_hash,
            )
            if existing_ref is None:
                is_primary = (
                    session_kind == "assistant"
                    and self._primary_session_row(connection, scope_ref) is None
                )
                session_ref = self._insert_companion_session_row(
                    connection,
                    scope_ref,
                    session_kind=session_kind,
                    title=clean_title
                    or ("主研究助手" if is_primary else ("研究助手" if session_kind == "assistant" else "新写作会话")),
                    is_primary=is_primary,
                )
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "companion_session_create",
                    command_hash,
                    session_ref,
                )
                connection.execute(
                    text(
                        "UPDATE human_collaboration_state SET revision = revision + 1, "
                        "companion_session_count = companion_session_count + 1 "
                        "WHERE singleton = 'owner'"
                    )
                )
                self._feed.record(
                    connection,
                    "human_collaboration.companion_session_created",
                    {
                        "scope_ref": scope_ref,
                        "session_ref": session_ref,
                        "session_kind": session_kind,
                    },
                )
            else:
                session_ref = str(existing_ref)
            row = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions WHERE session_ref = :session_ref"
                ),
                {"session_ref": session_ref},
            ).one()
            return self._build_session_summary(connection, row)

    def update_companion_session(
        self,
        scope_ref: str,
        session_ref: str,
        *,
        title: str | None = None,
        update_title: bool = False,
        status: str | None = None,
    ) -> dict[str, object]:
        """Rename or close/archive an assistant or writing session."""
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        session_ref = _text(session_ref, "companion_session_invalid", 64)
        clean_title = _session_title(title) if update_title else None
        if status is not None and status not in {"open", "closed"}:
            raise OwnerConflict("companion_session_status_invalid")
        with self._database.fenced_write() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions "
                    "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                ),
                {"session_ref": session_ref, "scope_ref": scope_ref},
            ).first()
            if row is None:
                raise OwnerConflict("companion_session_not_found")
            if row.session_kind == "side":
                raise OwnerConflict("companion_side_read_only")
            now = time.time()
            next_title = clean_title if update_title else row.title
            next_status = status if status is not None else str(row.status)
            next_primary = int(row.is_primary)
            next_native = row.native_session_ref
            if next_status == "closed" and row.status != "closed":
                pending = connection.execute(
                    text(
                        "SELECT COUNT(*) FROM hc_companion_turns "
                        "WHERE session_ref = :session_ref "
                        "AND assistant_status IN ('queued', 'processing')"
                    ),
                    {"session_ref": session_ref},
                ).scalar_one()
                if pending:
                    raise OwnerConflict("companion_session_busy")
                # Also ensure any active /side slot on a closing writing session is idle and closed.
                active_side = connection.execute(
                    text(
                        "SELECT session_ref FROM hc_companion_sessions "
                        "WHERE parent_session_ref = :session_ref "
                        "AND session_kind = 'side' AND status = 'open'"
                    ),
                    {"session_ref": session_ref},
                ).first()
                if active_side is not None:
                    side_pending = connection.execute(
                        text(
                            "SELECT COUNT(*) FROM hc_companion_turns "
                            "WHERE session_ref = :side_ref "
                            "AND assistant_status IN ('queued', 'processing')"
                        ),
                        {"side_ref": active_side.session_ref},
                    ).scalar_one()
                    if side_pending:
                        raise OwnerConflict("companion_session_busy")
                    connection.execute(
                        text(
                            "UPDATE hc_companion_sessions "
                            "SET status = 'closed', native_session_ref = NULL, "
                            "writing_snapshot_ref = NULL, writing_snapshot_delivered_ref = NULL, "
                            "updated_at = :now "
                            "WHERE session_ref = :side_ref"
                        ),
                        {"side_ref": active_side.session_ref, "now": now},
                    )
                next_primary = 0
                next_native = None
            if next_status == "closed":
                connection.execute(
                    text(
                        "UPDATE hc_companion_sessions "
                        "SET title = :title, status = :status, is_primary = :is_primary, "
                        "native_session_ref = :native_session_ref, "
                        "writing_snapshot_ref = NULL, writing_snapshot_delivered_ref = NULL, "
                        "updated_at = :now "
                        "WHERE session_ref = :session_ref"
                    ),
                    {
                        "title": next_title,
                        "status": next_status,
                        "is_primary": next_primary,
                        "native_session_ref": next_native,
                        "now": now,
                        "session_ref": session_ref,
                    },
                )
                self._prune_unreferenced_writing_snapshots(connection)
            else:
                connection.execute(
                    text(
                        "UPDATE hc_companion_sessions "
                        "SET title = :title, status = :status, is_primary = :is_primary, "
                        "native_session_ref = :native_session_ref, updated_at = :now "
                        "WHERE session_ref = :session_ref"
                    ),
                    {
                        "title": next_title,
                        "status": next_status,
                        "is_primary": next_primary,
                        "native_session_ref": next_native,
                        "now": now,
                        "session_ref": session_ref,
                    },
                )
            connection.execute(
                text(
                    "UPDATE human_collaboration_state SET revision = revision + 1 "
                    "WHERE singleton = 'owner'"
                )
            )
            self._feed.record(
                connection,
                "human_collaboration.companion_session_updated",
                {
                    "scope_ref": scope_ref,
                    "session_ref": session_ref,
                    "status": next_status,
                },
            )
            updated = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions WHERE session_ref = :session_ref"
                ),
                {"session_ref": session_ref},
            ).one()
            return self._build_session_summary(connection, updated)

    def list_companion_sessions(
        self,
        scope_ref: str,
        *,
        kind: str = "all",
        include_closed: bool = False,
    ) -> list[dict[str, object]]:
        """List formal assistant/writing sessions for a scope (never exposes /side rows directly)."""
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        if kind not in {"all", "assistant", "writing"}:
            raise OwnerConflict("companion_session_kind_invalid")
        clauses = ["scope_ref = :scope_ref", "session_kind != 'side'"]
        params: dict[str, object] = {"scope_ref": scope_ref}
        if kind != "all":
            clauses.append("session_kind = :kind")
            params["kind"] = kind
        if not include_closed:
            clauses.append("status = 'open'")
        where_sql = " AND ".join(clauses)
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    f"SELECT * FROM hc_companion_sessions WHERE {where_sql} "
                    "ORDER BY is_primary DESC, updated_at DESC, created_at DESC, session_ref DESC"
                ),
                params,
            ).all()
            return [self._build_session_summary(connection, row) for row in rows]

    def query_companion_session_messages(
        self,
        scope_ref: str,
        session_ref: str,
        *,
        limit: int = 100,
        before_ordinal: int | None = None,
    ) -> dict[str, object]:
        """Bounded per-session message page so 100-cycle projects never bloat snapshots."""
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        session_ref = _text(session_ref, "companion_session_invalid", 64)
        bounded_limit = max(1, min(int(limit), 200))
        with self._database.read() as connection:
            session_row = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions "
                    "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                ),
                {"session_ref": session_ref, "scope_ref": scope_ref},
            ).first()
            if session_row is None:
                raise OwnerConflict("companion_session_not_found")
            params: dict[str, object] = {
                "session_ref": session_ref,
                "limit_plus_one": bounded_limit + 1,
            }
            ordinal_clause = ""
            if before_ordinal is not None:
                ordinal_clause = "AND ordinal < :before_ordinal "
                params["before_ordinal"] = int(before_ordinal)
            fetched = connection.execute(
                text(
                    "SELECT turns.*, sessions.scope_ref FROM hc_companion_turns AS turns "
                    "JOIN hc_companion_sessions AS sessions ON sessions.session_ref = turns.session_ref "
                    f"WHERE turns.session_ref = :session_ref {ordinal_clause}"
                    "ORDER BY turns.ordinal DESC LIMIT :limit_plus_one"
                ),
                params,
            ).all()
            has_more = len(fetched) > bounded_limit
            page_rows = list(reversed(fetched[:bounded_limit]))
            turns = [_public_turn(item) for item in page_rows]
            summary = self._build_session_summary(connection, session_row)
        next_before = int(turns[0]["ordinal"]) if has_more and turns else None
        messages = _flatten_turns_to_messages(
            scope_ref,
            turns,
            session_kind_by_ref={session_ref: str(summary["session_kind"])},
        )
        return {
            "session": summary,
            "turns": turns,
            "messages": messages,
            "has_more": has_more,
            "next_before_ordinal": next_before,
        }

    def query_side_session(
        self,
        scope_ref: str,
        parent_session_ref: str,
        *,
        limit: int = 100,
        before_ordinal: int | None = None,
    ) -> dict[str, object]:
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        parent_session_ref = _text(parent_session_ref, "companion_session_invalid", 64)
        with self._database.read() as connection:
            parent = connection.execute(
                text(
                    "SELECT session_ref, session_kind FROM hc_companion_sessions "
                    "WHERE session_ref = :parent_ref AND scope_ref = :scope_ref"
                ),
                {"parent_ref": parent_session_ref, "scope_ref": scope_ref},
            ).first()
            if parent is None:
                raise OwnerConflict("companion_session_not_found")
            if parent.session_kind != "writing":
                raise OwnerConflict("companion_side_requires_writing_session")
            side = connection.execute(
                text(
                    "SELECT session_ref FROM hc_companion_sessions "
                    "WHERE parent_session_ref = :parent_ref "
                    "AND session_kind = 'side' AND status = 'open' LIMIT 1"
                ),
                {"parent_ref": parent_session_ref},
            ).first()
        if side is None:
            return {
                "parent_session_ref": parent_session_ref,
                "side_session": None,
                "turns": [],
                "messages": [],
                "has_more": False,
                "next_before_ordinal": None,
            }
        page = self.query_companion_session_messages(
            scope_ref,
            str(side.session_ref),
            limit=limit,
            before_ordinal=before_ordinal,
        )
        return {
            "parent_session_ref": parent_session_ref,
            "side_session": page["session"],
            "turns": page["turns"],
            "messages": page["messages"],
            "has_more": page["has_more"],
            "next_before_ordinal": page["next_before_ordinal"],
        }

    def send_side_message(
        self,
        scope_ref: str,
        parent_session_ref: str,
        message: str,
        idempotency_key: str,
    ) -> dict[str, object]:
        """Enqueue a read-only /side follow-up turn without ever blocking the parent writing session."""
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        parent_session_ref = _text(parent_session_ref, "companion_session_invalid", 64)
        _text(message, "companion_message_required", 256 * 1024)
        _reject_secret_content(message)
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {
                "command": "send_side_message",
                "scope_ref": scope_ref,
                "parent_session_ref": parent_session_ref,
                "message": message,
            }
        )
        with self._database.read() as connection:
            replay = connection.execute(
                text(
                    "SELECT interaction_ref, command_hash FROM hc_companion_turns "
                    "WHERE idempotency_key = :idempotency_key"
                ),
                {"idempotency_key": idempotency_key},
            ).first()
        if replay is not None:
            if replay.command_hash != command_hash:
                raise OwnerConflict("idempotency_conflict")
            return self._query_turn(str(replay.interaction_ref))
        with self._database.fenced_write() as connection:
            existing = connection.execute(
                text(
                    "SELECT interaction_ref, command_hash FROM hc_companion_turns "
                    "WHERE idempotency_key = :idempotency_key"
                ),
                {"idempotency_key": idempotency_key},
            ).first()
            if existing is not None:
                if existing.command_hash != command_hash:
                    raise OwnerConflict("idempotency_conflict")
                interaction_ref = str(existing.interaction_ref)
            else:
                parent = connection.execute(
                    text(
                        "SELECT session_ref, session_kind, status, title FROM hc_companion_sessions "
                        "WHERE session_ref = :parent_ref AND scope_ref = :scope_ref"
                    ),
                    {"parent_ref": parent_session_ref, "scope_ref": scope_ref},
                ).first()
                if parent is None:
                    raise OwnerConflict("companion_session_not_found")
                if parent.session_kind != "writing":
                    raise OwnerConflict("companion_side_requires_writing_session")
                if parent.status != "open":
                    raise OwnerConflict("companion_session_closed")
                pending_count = int(
                    connection.execute(
                        text(
                            "SELECT COUNT(*) FROM hc_companion_turns "
                            "WHERE assistant_status IN ('queued', 'processing')"
                        )
                    ).scalar_one()
                )
                if pending_count >= _MAX_PENDING_COMPANION_TURNS:
                    raise OwnerConflict("companion_queue_full")
                side_row = connection.execute(
                    text(
                        "SELECT session_ref, native_session_generation, native_session_ref "
                        "FROM hc_companion_sessions "
                        "WHERE parent_session_ref = :parent_ref "
                        "AND session_kind = 'side' AND status = 'open' LIMIT 1"
                    ),
                    {"parent_ref": parent_session_ref},
                ).first()
                created_side = False
                if side_row is None:
                    side_ref = self._insert_companion_session_row(
                        connection,
                        scope_ref,
                        session_kind="side",
                        title=f"{parent.title or '写作'} · /side",
                        is_primary=False,
                        parent_session_ref=parent_session_ref,
                    )
                    created_side = True
                    native_gen = 1
                    native_ref = None
                else:
                    side_ref = str(side_row.session_ref)
                    native_gen = int(side_row.native_session_generation)
                    native_ref = side_row.native_session_ref
                ordinal = int(
                    connection.execute(
                        text(
                            "SELECT COALESCE(MAX(ordinal), 0) + 1 FROM hc_companion_turns "
                            "WHERE session_ref = :session_ref"
                        ),
                        {"session_ref": side_ref},
                    ).scalar_one()
                )
                now = time.time()
                interaction_ref = new_ref("interaction")
                connection.execute(
                    text(
                        "INSERT INTO hc_companion_turns (interaction_ref, session_ref, "
                        "ordinal, message, display_message, message_hash, view_context_json, "
                        "view_context_hash, guidance_options_json, guidance_options_hash, "
                        "assistant_status, attempt_count, idempotency_key, command_hash, "
                        "created_at, updated_at, native_session_generation, native_session_ref, "
                        "writing_model_json) VALUES (:interaction_ref, :session_ref, :ordinal, "
                        ":message, NULL, :message_hash, NULL, NULL, NULL, NULL, 'queued', 0, "
                        ":idempotency_key, :command_hash, :now, :now, :native_session_generation, "
                        ":native_session_ref, NULL)"
                    ),
                    {
                        "interaction_ref": interaction_ref,
                        "session_ref": side_ref,
                        "ordinal": ordinal,
                        "message": message,
                        "message_hash": canonical_hash(message),
                        "idempotency_key": idempotency_key,
                        "command_hash": command_hash,
                        "now": now,
                        "native_session_generation": native_gen,
                        "native_session_ref": native_ref,
                    },
                )
                connection.execute(
                    text(
                        "UPDATE hc_companion_sessions SET updated_at = :now "
                        "WHERE session_ref = :session_ref"
                    ),
                    {"now": now, "session_ref": side_ref},
                )
                connection.execute(
                    text(
                        "UPDATE human_collaboration_state SET revision = revision + 1, "
                        "companion_session_count = companion_session_count + :created_side, "
                        "pending_companion_turn_count = pending_companion_turn_count + 1 "
                        "WHERE singleton = 'owner'"
                    ),
                    {"created_side": 1 if created_side else 0},
                )
                self._feed.record(
                    connection,
                    "human_collaboration.companion_message_queued",
                    {
                        "scope_ref": scope_ref,
                        "session_ref": side_ref,
                        "session_kind": "side",
                        "parent_session_ref": parent_session_ref,
                        "interaction_ref": interaction_ref,
                    },
                )
        return self._query_turn(interaction_ref)

    def clear_side_session(
        self, scope_ref: str, parent_session_ref: str
    ) -> dict[str, object]:
        """Clear and burn the active /side slot on a writing session, cancelling any in-flight turn."""
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        parent_session_ref = _text(parent_session_ref, "companion_session_invalid", 64)
        processing_refs: list[str] = []
        with self._database.fenced_write() as connection:
            parent = connection.execute(
                text(
                    "SELECT session_ref, session_kind FROM hc_companion_sessions "
                    "WHERE session_ref = :parent_ref AND scope_ref = :scope_ref"
                ),
                {"parent_ref": parent_session_ref, "scope_ref": scope_ref},
            ).first()
            if parent is None:
                raise OwnerConflict("companion_session_not_found")
            if parent.session_kind != "writing":
                raise OwnerConflict("companion_side_requires_writing_session")
            side = connection.execute(
                text(
                    "SELECT session_ref FROM hc_companion_sessions "
                    "WHERE parent_session_ref = :parent_ref "
                    "AND session_kind = 'side' AND status = 'open' LIMIT 1"
                ),
                {"parent_ref": parent_session_ref},
            ).first()
            if side is None:
                return {
                    "parent_session_ref": parent_session_ref,
                    "cleared": False,
                    "cleared_session_ref": None,
                }
            side_ref = str(side.session_ref)
            now = time.time()
            processing_rows = connection.execute(
                text(
                    "SELECT turns.interaction_ref, controls.control_revision "
                    "FROM hc_companion_turns AS turns "
                    "LEFT JOIN ar_run_controls AS controls "
                    "ON controls.run_ref = turns.interaction_ref "
                    "AND controls.run_kind = 'companion' "
                    "AND controls.root_session_ref = turns.session_ref "
                    "AND controls.attempt_generation = turns.attempt_count "
                    "WHERE turns.session_ref = :side_ref "
                    "AND turns.assistant_status = 'processing'"
                ),
                {"side_ref": side_ref},
            ).all()
            cancel_job_refs: list[str] = []
            for item in processing_rows:
                interaction_ref = str(item.interaction_ref)
                if item.control_revision is not None and int(item.control_revision) > 1:
                    cancel_job_refs.append(
                        _companion_continuation_job_ref(
                            interaction_ref, int(item.control_revision)
                        )
                    )
                cancel_job_refs.append(_companion_operation_ref(interaction_ref))
            cancelled_queued = connection.execute(
                text(
                    "UPDATE hc_companion_turns "
                    "SET assistant_status = 'failed', reason_code = 'side_session_cleared', "
                    "next_retry_at = NULL, updated_at = :now "
                    "WHERE session_ref = :side_ref AND assistant_status = 'queued'"
                ),
                {"side_ref": side_ref, "now": now},
            )
            connection.execute(
                text(
                    "UPDATE hc_companion_sessions "
                    "SET status = 'closed', native_session_ref = NULL, "
                    "writing_snapshot_ref = NULL, writing_snapshot_delivered_ref = NULL, "
                    "updated_at = :now "
                    "WHERE session_ref = :side_ref"
                ),
                {"side_ref": side_ref, "now": now},
            )
            self._prune_unreferenced_writing_snapshots(connection)
            connection.execute(
                text(
                    "UPDATE human_collaboration_state SET revision = revision + 1, "
                    "pending_companion_turn_count = (SELECT COUNT(*) FROM hc_companion_turns "
                    "WHERE assistant_status IN ('queued', 'processing')) "
                    "WHERE singleton = 'owner'"
                )
            )
            self._feed.record(
                connection,
                "human_collaboration.companion_side_cleared",
                {
                    "scope_ref": scope_ref,
                    "parent_session_ref": parent_session_ref,
                    "cleared_session_ref": side_ref,
                    "cancelled_queued_count": int(cancelled_queued.rowcount or 0),
                },
            )
        cancel_job = getattr(self._drafting_provider, "cancel_job", None)
        if callable(cancel_job):
            for job_ref in cancel_job_refs:
                try:
                    cancel_job(job_ref)
                except Exception:
                    pass
        return {
            "parent_session_ref": parent_session_ref,
            "cleared": True,
            "cleared_session_ref": side_ref,
        }

    def fork_side_session(
        self,
        scope_ref: str,
        parent_session_ref: str,
        idempotency_key: str,
        *,
        title: str | None = None,
    ) -> dict[str, object]:
        """Promote the active /side thread into a standalone formal writing session and free the parent slot."""
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        parent_session_ref = _text(parent_session_ref, "companion_session_invalid", 64)
        _idempotency_key(idempotency_key)
        clean_title = _session_title(title)
        command_hash = canonical_hash(
            {
                "command": "fork_side_session",
                "scope_ref": scope_ref,
                "parent_session_ref": parent_session_ref,
                "title": clean_title,
            }
        )
        with self._database.fenced_write() as connection:
            existing_ref = _collaboration_command(
                connection,
                idempotency_key,
                "companion_side_fork",
                command_hash,
            )
            if existing_ref is None:
                parent = connection.execute(
                    text(
                        "SELECT * FROM hc_companion_sessions "
                        "WHERE session_ref = :parent_ref AND scope_ref = :scope_ref"
                    ),
                    {"parent_ref": parent_session_ref, "scope_ref": scope_ref},
                ).first()
                if parent is None:
                    raise OwnerConflict("companion_session_not_found")
                if parent.session_kind != "writing":
                    raise OwnerConflict("companion_side_requires_writing_session")
                side = connection.execute(
                    text(
                        "SELECT * FROM hc_companion_sessions "
                        "WHERE parent_session_ref = :parent_ref "
                        "AND session_kind = 'side' AND status = 'open' LIMIT 1"
                    ),
                    {"parent_ref": parent_session_ref},
                ).first()
                if side is None:
                    raise OwnerConflict("companion_side_not_found")
                side_ref = str(side.session_ref)
                side_pending = connection.execute(
                    text(
                        "SELECT COUNT(*) FROM hc_companion_turns "
                        "WHERE session_ref = :side_ref "
                        "AND assistant_status IN ('queued', 'processing')"
                    ),
                    {"side_ref": side_ref},
                ).scalar_one()
                if side_pending:
                    raise OwnerConflict("companion_session_busy")
                now = time.time()
                next_generation = int(side.native_session_generation) + 1
                parent_config = _decode_writing_config(parent.writing_config_json)
                inherited_config: dict[str, object] | None = None
                if parent_config is not None:
                    doc_type = str(parent_config.get("document_type") or "report")
                    inherited_config = {
                        **parent_config,
                        "output_directory": default_writing_output_directory(
                            doc_type, side_ref
                        ),
                    }
                cloned_snapshot_ref: str | None = None
                if getattr(parent, "writing_snapshot_ref", None):
                    parent_snap_row = connection.execute(
                        text(
                            "SELECT * FROM hc_writing_snapshots "
                            "WHERE snapshot_ref = :snap_ref LIMIT 1"
                        ),
                        {"snap_ref": parent.writing_snapshot_ref},
                    ).first()
                    if parent_snap_row is not None:
                        cloned_snapshot_ref = new_ref("wsnap")
                        try:
                            cloned_manifest = json.loads(parent_snap_row.manifest_json)
                        except (TypeError, ValueError):
                            cloned_manifest = {}
                        if isinstance(cloned_manifest, dict):
                            cloned_manifest["snapshot_ref"] = cloned_snapshot_ref
                        connection.execute(
                            text(
                                "INSERT INTO hc_writing_snapshots ("
                                "snapshot_ref, quest_ref, session_ref, observed_at, goal_revision_ref, "
                                "availability, manifest_json, protected_asset_refs_json, protected_paths_json, created_at"
                                ") VALUES ("
                                ":snapshot_ref, :quest_ref, :session_ref, :observed_at, :goal_revision_ref, "
                                ":availability, :manifest_json, :protected_asset_refs_json, :protected_paths_json, :created_at"
                                ")"
                            ),
                            {
                                "snapshot_ref": cloned_snapshot_ref,
                                "quest_ref": parent_snap_row.quest_ref,
                                "session_ref": side_ref,
                                "observed_at": parent_snap_row.observed_at,
                                "goal_revision_ref": parent_snap_row.goal_revision_ref,
                                "availability": parent_snap_row.availability,
                                "manifest_json": canonical_json(cloned_manifest),
                                "protected_asset_refs_json": parent_snap_row.protected_asset_refs_json,
                                "protected_paths_json": parent_snap_row.protected_paths_json,
                                "created_at": now,
                            },
                        )
                        if inherited_config is not None:
                            inherited_config["snapshot_ref"] = cloned_snapshot_ref
                            inherited_config["basis_observed_at"] = str(parent_snap_row.observed_at)
                promoted_title = clean_title or f"{parent.title or '写作'} · 独立分支"
                connection.execute(
                    text(
                        "INSERT INTO hc_companion_native_sessions "
                        "(session_ref, generation, native_session_ref, created_at) "
                        "VALUES (:session_ref, :generation, NULL, :now)"
                    ),
                    {
                        "session_ref": side_ref,
                        "generation": next_generation,
                        "now": now,
                    },
                )
                connection.execute(
                    text(
                        "UPDATE hc_companion_sessions "
                        "SET session_kind = 'writing', parent_session_ref = NULL, "
                        "forked_from_session_ref = :parent_ref, title = :title, "
                        "writing_config_json = :writing_config_json, "
                        "writing_snapshot_ref = :writing_snapshot_ref, "
                        "writing_snapshot_delivered_ref = :writing_snapshot_ref, "
                        "native_session_generation = :generation, "
                        "native_session_ref = NULL, updated_at = :now "
                        "WHERE session_ref = :side_ref AND status = 'open'"
                    ),
                    {
                        "parent_ref": parent_session_ref,
                        "title": promoted_title,
                        "writing_config_json": (
                            None
                            if inherited_config is None
                            else canonical_json(inherited_config)
                        ),
                        "writing_snapshot_ref": cloned_snapshot_ref,
                        "generation": next_generation,
                        "now": now,
                        "side_ref": side_ref,
                    },
                )
                self._prune_unreferenced_writing_snapshots(connection)
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "companion_side_fork",
                    command_hash,
                    side_ref,
                )
                connection.execute(
                    text(
                        "UPDATE human_collaboration_state SET revision = revision + 1 "
                        "WHERE singleton = 'owner'"
                    )
                )
                self._feed.record(
                    connection,
                    "human_collaboration.companion_side_forked",
                    {
                        "scope_ref": scope_ref,
                        "parent_session_ref": parent_session_ref,
                        "session_ref": side_ref,
                    },
                )
            else:
                side_ref = str(existing_ref)
            promoted = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions WHERE session_ref = :session_ref"
                ),
                {"session_ref": side_ref},
            ).one()
            return self._build_session_summary(connection, promoted)

    def start_new_companion_session(
        self,
        scope_ref: str,
        idempotency_key: str,
        *,
        session_ref: str | None = None,
    ) -> dict[str, object]:
        """Rotate native generation on one idle session; retries return the original switch."""
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        _idempotency_key(idempotency_key)
        if session_ref is not None:
            session_ref = _text(session_ref, "companion_session_invalid", 64)
        with self._database.fenced_write() as connection:
            return self._switch_companion_session(
                connection, scope_ref, idempotency_key, session_ref=session_ref
            )

    def _switch_companion_session(
        self,
        connection,
        scope_ref: str,
        idempotency_key: str,
        *,
        session_ref: str | None = None,
        clear_writing_config: bool = True,
    ) -> dict[str, object]:
        """Rotate native generation for a single session only when THAT session is idle."""
        command_payload: dict[str, object] = {
            "command": "start_new_companion_session",
            "scope_ref": scope_ref,
        }
        if session_ref is not None:
            command_payload["session_ref"] = session_ref
        command_hash = canonical_hash(command_payload)
        switch_ref = _collaboration_command(
            connection, idempotency_key, "companion_session_new", command_hash
        )
        if switch_ref is None:
            if session_ref is not None:
                session = connection.execute(
                    text(
                        "SELECT * FROM hc_companion_sessions "
                        "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                    ),
                    {"session_ref": session_ref, "scope_ref": scope_ref},
                ).first()
                if session is None:
                    raise OwnerConflict("companion_session_not_found")
                if session.status != "open":
                    raise OwnerConflict("companion_session_closed")
                if session.session_kind == "side":
                    raise OwnerConflict("companion_side_read_only")
                target_ref = str(session.session_ref)
                created = False
            else:
                target_ref, created = self._ensure_companion_session_row(
                    connection, scope_ref
                )
                session = connection.execute(
                    text(
                        "SELECT * FROM hc_companion_sessions WHERE session_ref = :session_ref"
                    ),
                    {"session_ref": target_ref},
                ).one()
            pending = connection.execute(
                text(
                    "SELECT COUNT(*) FROM hc_companion_turns WHERE session_ref = :session_ref "
                    "AND assistant_status IN ('queued','processing')"
                ),
                {"session_ref": target_ref},
            ).scalar_one()
            if pending:
                raise OwnerConflict("companion_session_busy")
            generation = int(session.native_session_generation) + 1
            now = time.time()
            switch_ref = new_ref("companion_switch")
            connection.execute(
                text(
                    "INSERT INTO hc_companion_native_sessions (session_ref,generation,created_at) "
                    "VALUES (:session_ref,:generation,:now)"
                ),
                {"session_ref": target_ref, "generation": generation, "now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO hc_companion_session_switches "
                    "(switch_ref,scope_ref,session_ref,generation,previous_native_session_ref,created_at) "
                    "VALUES (:switch_ref,:scope_ref,:session_ref,:generation,:previous,:now)"
                ),
                {
                    "switch_ref": switch_ref,
                    "scope_ref": scope_ref,
                    "session_ref": target_ref,
                    "generation": generation,
                    "previous": session.native_session_ref,
                    "now": now,
                },
            )
            if clear_writing_config:
                connection.execute(
                    text(
                        "UPDATE hc_companion_sessions SET native_session_ref=NULL, "
                        "native_session_generation=:generation, writing_config_json=NULL, "
                        "writing_snapshot_ref=NULL, writing_snapshot_delivered_ref=NULL, "
                        "updated_at=:now WHERE session_ref=:session_ref"
                    ),
                    {"session_ref": target_ref, "generation": generation, "now": now},
                )
                self._prune_unreferenced_writing_snapshots(connection)
            else:
                connection.execute(
                    text(
                        "UPDATE hc_companion_sessions SET native_session_ref=NULL, "
                        "native_session_generation=:generation, updated_at=:now "
                        "WHERE session_ref=:session_ref"
                    ),
                    {"session_ref": target_ref, "generation": generation, "now": now},
                )
            _record_collaboration_command(
                connection, idempotency_key, "companion_session_new", command_hash, switch_ref
            )
            connection.execute(
                text(
                    "UPDATE human_collaboration_state SET revision=revision+1, "
                    "companion_session_count=companion_session_count+:created WHERE singleton='owner'"
                ),
                {"created": int(created)},
            )
            self._feed.record(
                connection,
                "human_collaboration.companion_session_switched",
                {
                    "switch_ref": switch_ref,
                    "scope_ref": scope_ref,
                    "session_ref": target_ref,
                    "native_session_generation": generation,
                },
            )
        switch = connection.execute(
            text("SELECT * FROM hc_companion_session_switches WHERE switch_ref=:switch_ref"),
            {"switch_ref": switch_ref},
        ).one()
        return {
            "scope_ref": switch.scope_ref,
            "session_ref": switch.session_ref,
            "status": "switched",
            "switch_ref": switch.switch_ref,
            "native_session_generation": int(switch.generation),
            "native_session_ref": None,
            "previous_native_session_ref": switch.previous_native_session_ref,
        }

    def send_companion_message(
        self,
        scope_ref: str,
        message: str,
        idempotency_key: str,
        *,
        session_ref: str | None = None,
        view_context: dict[str, object] | None = None,
        guidance_options: dict[str, object] | None = None,
        writing_request: dict[str, object] | None = None,
        prepare_writing: Callable[[str], tuple[str, dict[str, object]]] | Callable[[], str] | None = None,
    ) -> dict[str, object]:
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        if session_ref is not None:
            session_ref = _text(session_ref, "companion_session_invalid", 64)
        # The UI text limit remains 12k. Structured writing selections are
        # rendered by the authenticated API into the same durable turn.
        _text(message, "companion_message_required", 256 * 1024)
        _reject_secret_content(message)
        _idempotency_key(idempotency_key)
        guidance_options = _guidance_options(guidance_options)
        if view_context is not None:
            view_context = _document(
                view_context,
                "companion_view_context_invalid",
            )
            _reject_secret_content(view_context)
        command_hash = canonical_hash(
            {
                "command": "send_companion_message",
                **({} if session_ref is None else {"session_ref": session_ref}),
                **({} if writing_request is None else {"writing_request": writing_request}),
                "scope_ref": scope_ref,
                "message": message,
                **({} if guidance_options is None else {"guidance_options": guidance_options}),
                **(
                    {}
                    if view_context is None
                    else {"view_context": view_context}
                ),
            }
        )
        with self._database.read() as connection:
            replay = connection.execute(
                text(
                    "SELECT interaction_ref, command_hash FROM "
                    "hc_companion_turns WHERE idempotency_key = :idempotency_key"
                ),
                {"idempotency_key": idempotency_key},
            ).first()
            explicit_session = (
                connection.execute(
                    text(
                        "SELECT session_ref, session_kind, status FROM hc_companion_sessions "
                        "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                    ),
                    {"session_ref": session_ref, "scope_ref": scope_ref},
                ).first()
                if session_ref is not None
                else None
            )
        if replay is not None:
            if replay.command_hash != command_hash:
                raise OwnerConflict("idempotency_conflict")
            return self._query_turn(str(replay.interaction_ref))
        if session_ref is not None:
            if explicit_session is None:
                raise OwnerConflict("companion_session_not_found")
            if explicit_session.status != "open":
                raise OwnerConflict("companion_session_closed")
            if explicit_session.session_kind == "side":
                if writing_request is not None or guidance_options is not None:
                    raise OwnerConflict("companion_side_read_only")
        if view_context is not None:
            if self._context_resolver is None:
                raise OwnerConflict(
                    "companion_view_context_verifier_unavailable"
                )
            resolved = self._context_resolver(scope_ref, view_context)
            _reject_secret_content(
                _document(
                    resolved,
                    "companion_context_invalid",
                    max_bytes=COMPANION_CONTEXT_MAX_BYTES,
                )
            )
        display_message = message if writing_request is not None else None
        planned_writing_session_ref: str | None = None
        prepared_writing_config: dict[str, object] | None = None
        prepared_writing_snapshot = None
        if writing_request is not None:
            _reject_secret_content(writing_request)
            if prepare_writing is None:
                raise OwnerConflict("writing_context_unavailable")
            planned_writing_session_ref = (
                session_ref if session_ref is not None else new_ref("companion_session")
            )
            try:
                prepared = prepare_writing(planned_writing_session_ref)  # type: ignore[call-arg]
            except TypeError:
                prepared = prepare_writing()  # type: ignore[call-arg]
            if isinstance(prepared, tuple):
                if len(prepared) == 3:
                    message, prepared_writing_config, prepared_writing_snapshot = prepared
                else:
                    message, prepared_writing_config = prepared
            else:
                message = prepared
            _text(message, "companion_message_required", 256 * 1024)
            _reject_secret_content(message)
        with self._database.fenced_write() as connection:
            existing = connection.execute(
                text(
                    "SELECT * FROM hc_companion_turns WHERE idempotency_key = "
                    ":idempotency_key"
                ),
                {"idempotency_key": idempotency_key},
            ).first()
            if existing is not None:
                if existing.command_hash != command_hash:
                    raise OwnerConflict("idempotency_conflict")
                interaction_ref = existing.interaction_ref
            else:
                pending_count = int(
                    connection.execute(
                        text(
                            "SELECT COUNT(*) FROM hc_companion_turns WHERE "
                            "assistant_status IN ('queued', 'processing')"
                        )
                    ).scalar_one()
                )
                if pending_count >= _MAX_PENDING_COMPANION_TURNS:
                    raise OwnerConflict("companion_queue_full")
                now = time.time()
                created_session = False
                if session_ref is not None:
                    target_row = connection.execute(
                        text(
                            "SELECT * FROM hc_companion_sessions "
                            "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                        ),
                        {"session_ref": session_ref, "scope_ref": scope_ref},
                    ).first()
                    if target_row is None:
                        raise OwnerConflict("companion_session_not_found")
                    if target_row.status != "open":
                        raise OwnerConflict("companion_session_closed")
                    if target_row.session_kind == "side" and (
                        writing_request is not None or guidance_options is not None
                    ):
                        raise OwnerConflict("companion_side_read_only")
                    target_session_ref = str(target_row.session_ref)
                    if writing_request is not None:
                        existing_turns = int(
                            connection.execute(
                                text(
                                    "SELECT COUNT(*) FROM hc_companion_turns "
                                    "WHERE session_ref = :session_ref"
                                ),
                                {"session_ref": target_session_ref},
                            ).scalar_one()
                        )
                        if existing_turns > 0:
                            self._switch_companion_session(
                                connection,
                                scope_ref,
                                "writing-session:" + canonical_hash({"key": idempotency_key}),
                                session_ref=target_session_ref,
                                clear_writing_config=False,
                            )
                        if prepared_writing_config is not None:
                            connection.execute(
                                text(
                                    "UPDATE hc_companion_sessions "
                                    "SET writing_config_json = :cfg, updated_at = :now "
                                    "WHERE session_ref = :session_ref"
                                ),
                                {
                                    "cfg": canonical_json(prepared_writing_config),
                                    "now": now,
                                    "session_ref": target_session_ref,
                                },
                            )
                elif writing_request is not None:
                    # Launch a dedicated independent Writing session so concurrent
                    # writing and assistant chats never trigger companion_session_busy.
                    target_session_ref = self._insert_companion_session_row(
                        connection,
                        scope_ref,
                        session_ref=planned_writing_session_ref,
                        session_kind="writing",
                        title=_default_writing_title(writing_request),
                        is_primary=False,
                        writing_config=prepared_writing_config,
                    )
                    created_session = True
                else:
                    target_session_ref, created_session = (
                        self._ensure_companion_session_row(connection, scope_ref)
                    )
                if prepared_writing_snapshot is not None:
                    self._insert_writing_snapshot_row(
                        connection, target_session_ref, prepared_writing_snapshot, now
                    )
                    connection.execute(
                        text(
                            "UPDATE hc_companion_sessions "
                            "SET writing_snapshot_ref = :snap_ref, "
                            "writing_snapshot_delivered_ref = :snap_ref, updated_at = :now "
                            "WHERE session_ref = :session_ref"
                        ),
                        {
                            "snap_ref": prepared_writing_snapshot.snapshot_ref,
                            "now": now,
                            "session_ref": target_session_ref,
                        },
                    )
                    self._prune_unreferenced_writing_snapshots(connection)
                native = connection.execute(
                    text(
                        "SELECT native_session_generation, native_session_ref, session_kind "
                        "FROM hc_companion_sessions WHERE session_ref = :session_ref"
                    ),
                    {"session_ref": target_session_ref},
                ).one()
                ordinal = int(
                    connection.execute(
                        text(
                            "SELECT COALESCE(MAX(ordinal), 0) + 1 FROM "
                            "hc_companion_turns WHERE session_ref = :session_ref"
                        ),
                        {"session_ref": target_session_ref},
                    ).scalar_one()
                )
                interaction_ref = new_ref("interaction")
                connection.execute(
                    text(
                        "INSERT INTO hc_companion_turns (interaction_ref, session_ref, "
                        "ordinal, message, display_message, message_hash, view_context_json, "
                        "view_context_hash, guidance_options_json, guidance_options_hash, assistant_status, "
                        "attempt_count, idempotency_key, command_hash, created_at, "
                        "updated_at, native_session_generation, native_session_ref, writing_model_json) VALUES (:interaction_ref, :session_ref, :ordinal, "
                        ":message, :display_message, :message_hash, :view_context_json, "
                        ":view_context_hash, :guidance_options_json, :guidance_options_hash, 'queued', 0, :idempotency_key, "
                        ":command_hash, :now, :now, :native_session_generation, :native_session_ref, :writing_model_json)"
                    ),
                    {
                        "interaction_ref": interaction_ref,
                        "writing_model_json": (
                            None
                            if writing_request is None
                            else canonical_json(writing_request.get("model", {"kind": "current"}))
                        ),
                        "session_ref": target_session_ref,
                        "native_session_generation": int(native.native_session_generation),
                        "native_session_ref": native.native_session_ref,
                        "ordinal": ordinal,
                        "message": message,
                        "display_message": display_message,
                        "message_hash": canonical_hash(message),
                        "guidance_options_json": (
                            None if guidance_options is None else canonical_json(guidance_options)
                        ),
                        "guidance_options_hash": (
                            None if guidance_options is None else canonical_hash(guidance_options)
                        ),
                        "view_context_json": (
                            None if view_context is None else canonical_json(view_context)
                        ),
                        "view_context_hash": (
                            None if view_context is None else canonical_hash(view_context)
                        ),
                        "idempotency_key": idempotency_key,
                        "command_hash": command_hash,
                        "now": now,
                    },
                )
                connection.execute(
                    text(
                        "UPDATE hc_companion_sessions SET updated_at = :now "
                        "WHERE session_ref = :session_ref"
                    ),
                    {"now": now, "session_ref": target_session_ref},
                )
                connection.execute(
                    text(
                        "UPDATE human_collaboration_state SET revision = revision + 1, "
                        "companion_session_count = companion_session_count + "
                        ":created_session, pending_companion_turn_count = "
                        "pending_companion_turn_count + 1 WHERE singleton = 'owner'"
                    ),
                    {"created_session": 1 if created_session else 0},
                )
                self._feed.record(
                    connection,
                    "human_collaboration.companion_message_queued",
                    {
                        "scope_ref": scope_ref,
                        "session_ref": target_session_ref,
                        "session_kind": str(native.session_kind),
                        "interaction_ref": interaction_ref,
                    },
                )
        return self._query_turn(interaction_ref)

    def _build_side_seed_context(
        self,
        scope_ref: str,
        parent_session_ref: str,
    ) -> dict[str, object]:
        with self._database.read() as connection:
            parent = connection.execute(
                text(
                    "SELECT session_ref, title, native_session_ref, writing_config_json, writing_snapshot_ref "
                    "FROM hc_companion_sessions WHERE session_ref = :parent_ref"
                ),
                {"parent_ref": parent_session_ref},
            ).first()
            if parent is None:
                return {"mode": "summary_context", "parent_session_ref": parent_session_ref}
            parent_snapshot_manifest = self._load_writing_snapshot_manifest(
                connection, getattr(parent, "writing_snapshot_ref", None)
            )
            recent_rows = connection.execute(
                text(
                    "SELECT ordinal, message, display_message, assistant_status, assistant_content "
                    "FROM hc_companion_turns WHERE session_ref = :parent_ref "
                    "ORDER BY ordinal DESC LIMIT :limit"
                ),
                {"parent_ref": parent_session_ref, "limit": _SIDE_PARENT_RECENT_TURNS},
            ).all()
        recent_turns: list[dict[str, object]] = []
        for item in reversed(recent_rows):
            user_text = _bounded_excerpt(item.display_message or item.message)
            entry: dict[str, object] = {
                "ordinal": int(item.ordinal),
                "user_excerpt": user_text,
                "assistant_status": str(item.assistant_status),
            }
            if item.assistant_content:
                entry["assistant_excerpt"] = _bounded_excerpt(item.assistant_content)
            recent_turns.append(entry)
        deliverables: list[str] = []
        if callable(self._deliverables_lister):
            try:
                deliverables = list(self._deliverables_lister(scope_ref, parent_session_ref))[:30]
            except Exception:
                deliverables = []
        writing_config = _decode_writing_config(parent.writing_config_json)
        seed_context: dict[str, object] = {
            "parent_title": parent.title,
            "writing_config": writing_config,
            "deliverable_paths": deliverables,
            "recent_turns": recent_turns,
            "read_only": True,
        }
        if parent_snapshot_manifest is not None:
            seed_context["writing_snapshot"] = parent_snapshot_manifest
        init_result = self._side_thread_initializer.initialize(
            parent_session_ref=parent_session_ref,
            parent_native_session_ref=parent.native_session_ref,
            seed_context=seed_context,
        )
        return init_result.as_dict()

    def _build_forked_side_history(
        self,
        session_ref: str,
        current_generation: int,
    ) -> list[dict[str, object]]:
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    "SELECT ordinal, message, display_message, assistant_status, assistant_content "
                    "FROM hc_companion_turns "
                    "WHERE session_ref = :session_ref AND native_session_generation < :generation "
                    "ORDER BY ordinal DESC LIMIT :limit"
                ),
                {
                    "session_ref": session_ref,
                    "generation": current_generation,
                    "limit": _SIDE_PARENT_RECENT_TURNS,
                },
            ).all()
        history: list[dict[str, object]] = []
        for item in reversed(rows):
            entry: dict[str, object] = {
                "ordinal": int(item.ordinal),
                "user_excerpt": _bounded_excerpt(item.display_message or item.message),
                "assistant_status": str(item.assistant_status),
            }
            if item.assistant_content:
                entry["assistant_excerpt"] = _bounded_excerpt(item.assistant_content)
            history.append(entry)
        return history

    def process_drafting_once(self) -> bool:
        if self._recover_completed_companion_root_scope():
            return True
        now = time.time()
        has_retry_cols = getattr(self, "_has_turn_retry_columns", True)
        claimed_interaction_ref: str | None = None
        claimed_session_ref: str | None = None
        with self._database.fenced_write() as connection:
            with self._in_flight_lock:
                exclude_interactions = tuple(sorted(self._in_flight_interactions))
                exclude_sessions = tuple(sorted(self._in_flight_sessions))
            params: dict[str, object] = {"now": now} if has_retry_cols else {}
            exclusion_clauses = ["sessions.status = 'open'"]
            if exclude_interactions:
                placeholders = []
                for idx, val in enumerate(exclude_interactions):
                    key = f"ex_i_{idx}"
                    params[key] = val
                    placeholders.append(f":{key}")
                exclusion_clauses.append(
                    f"turns.interaction_ref NOT IN ({', '.join(placeholders)})"
                )
            if exclude_sessions:
                placeholders = []
                for idx, val in enumerate(exclude_sessions):
                    key = f"ex_s_{idx}"
                    params[key] = val
                    placeholders.append(f":{key}")
                exclusion_clauses.append(
                    f"turns.session_ref NOT IN ({', '.join(placeholders)})"
                )
            exclusion_sql = " AND ".join(exclusion_clauses)
            drafting_sql = (
                "SELECT turns.*, sessions.scope_ref, sessions.session_kind, "
                "sessions.parent_session_ref, sessions.forked_from_session_ref, "
                "sessions.writing_config_json, "
                "native.native_session_ref AS generation_native_session_ref "
                "FROM hc_companion_turns AS turns JOIN hc_companion_sessions AS "
                "sessions ON sessions.session_ref = turns.session_ref JOIN hc_companion_native_sessions AS native "
                "ON native.session_ref=turns.session_ref AND native.generation=turns.native_session_generation WHERE "
                f"{exclusion_sql} AND "
                "(turns.next_retry_at IS NULL OR turns.next_retry_at <= :now) AND ("
                "(turns.assistant_status = 'queued' AND NOT EXISTS (SELECT 1 FROM hc_companion_turns earlier "
                "WHERE earlier.session_ref=turns.session_ref AND earlier.ordinal<turns.ordinal "
                "AND earlier.assistant_status IN ('queued','processing'))) OR "
                "(turns.assistant_status = 'processing' AND ("
                "EXISTS (SELECT 1 FROM ar_run_controls AS controls WHERE "
                "controls.run_ref = turns.interaction_ref AND controls.run_kind = 'companion' "
                "AND controls.status IN ('running', 'completed') "
                "AND controls.attempt_generation = turns.attempt_count) "
                "OR (turns.next_retry_at IS NOT NULL AND NOT EXISTS ("
                "SELECT 1 FROM ar_run_controls AS controls WHERE "
                "controls.run_ref = turns.interaction_ref AND controls.run_kind = 'companion' "
                "AND controls.status NOT IN ('running', 'completed')"
                "))))) ORDER BY turns.created_at LIMIT 1"
                if has_retry_cols
                else
                "SELECT turns.*, sessions.scope_ref, sessions.session_kind, "
                "sessions.parent_session_ref, sessions.forked_from_session_ref, "
                "sessions.writing_config_json, "
                "native.native_session_ref AS generation_native_session_ref "
                "FROM hc_companion_turns AS turns JOIN hc_companion_sessions AS "
                "sessions ON sessions.session_ref = turns.session_ref JOIN hc_companion_native_sessions AS native "
                "ON native.session_ref=turns.session_ref AND native.generation=turns.native_session_generation WHERE "
                f"{exclusion_sql} AND "
                "((turns.assistant_status = 'queued' AND NOT EXISTS (SELECT 1 FROM hc_companion_turns earlier "
                "WHERE earlier.session_ref=turns.session_ref AND earlier.ordinal<turns.ordinal "
                "AND earlier.assistant_status IN ('queued','processing'))) OR "
                "(turns.assistant_status = 'processing' AND "
                "EXISTS (SELECT 1 FROM ar_run_controls AS controls WHERE "
                "controls.run_ref = turns.interaction_ref AND controls.run_kind = 'companion' "
                "AND controls.status IN ('running', 'completed') "
                "AND controls.attempt_generation = turns.attempt_count))) "
                "ORDER BY turns.created_at LIMIT 1"
            )
            row = connection.execute(text(drafting_sql), params).first()
            if row is None:
                return False
            updated = connection.execute(
                text(
                    "UPDATE hc_companion_turns SET assistant_status = 'processing', "
                    "attempt_count = attempt_count + :attempt_increment, reason_code "
                    "= NULL, native_session_ref=COALESCE(native_session_ref,:native_session_ref), updated_at = :now WHERE interaction_ref = "
                    ":interaction_ref AND assistant_status = :prior_status"
                ),
                {
                    "interaction_ref": row.interaction_ref,
                    "native_session_ref": row.generation_native_session_ref,
                    "attempt_increment": (
                        1 if row.assistant_status == "queued" else 0
                    ),
                    "prior_status": row.assistant_status,
                    "now": time.time(),
                },
            )
            if not updated.rowcount:
                return False
            claimed_interaction_ref = str(row.interaction_ref)
            claimed_session_ref = str(row.session_ref)
            with self._in_flight_lock:
                self._in_flight_interactions.add(claimed_interaction_ref)
                self._in_flight_sessions.add(claimed_session_ref)
        try:
            return self._execute_claimed_companion_turn(row)
        finally:
            with self._in_flight_lock:
                if claimed_interaction_ref is not None:
                    self._in_flight_interactions.discard(claimed_interaction_ref)
                if claimed_session_ref is not None:
                    self._in_flight_sessions.discard(claimed_session_ref)

    def _execute_claimed_companion_turn(self, row) -> bool:
        job_ref = _companion_operation_ref(str(row.interaction_ref))
        provider_job_ref = job_ref
        continuation_control_revision: int | None = None
        attempt_count = int(row.attempt_count) + (
            1 if row.assistant_status == "queued" else 0
        )
        is_side = str(getattr(row, "session_kind", "assistant")) == "side"
        writing_cfg = _decode_writing_config(getattr(row, "writing_config_json", None))
        session_output_dir = (
            str(writing_cfg["output_directory"])
            if isinstance(writing_cfg, dict) and isinstance(writing_cfg.get("output_directory"), str)
            else None
        )
        protection_effect = _companion_runtime_effect(
            scope_ref=str(row.scope_ref),
            interaction_ref=str(row.interaction_ref),
            attempt_count=attempt_count,
            job_ref=job_ref,
        )
        if self._runtime_protection is not None:
            try:
                self._runtime_protection.acquire(protection_effect)
            except RuntimeProtectionUnavailable as error:
                with self._database.write() as connection:
                    failed = connection.execute(
                        text(
                            "UPDATE hc_companion_turns SET assistant_status = "
                            "'failed', reason_code = :reason_code, updated_at = "
                            ":now WHERE interaction_ref = :interaction_ref AND "
                            "assistant_status = 'processing'"
                        ),
                        {
                            "interaction_ref": row.interaction_ref,
                            "reason_code": error.code,
                            "now": time.time(),
                        },
                    )
                    if not failed.rowcount:
                        return False
                    self._finish_companion_turn(
                        connection,
                        row.interaction_ref,
                        "human_collaboration.companion_reply_unavailable",
                    )
                    boundary = self._record_companion_runtime_boundary(
                        connection,
                        effect=protection_effect,
                        interaction_ref=str(row.interaction_ref),
                        attempt_count=attempt_count,
                    )
                self._finish_companion_runtime_boundary(boundary)
                return True
        root_runtime_scope: dict[str, object] | None = None
        try:
            view_context = _turn_view_context(row)
            if self._context_resolver is None:
                if view_context is not None:
                    raise OwnerConflict(
                        "companion_view_context_verifier_unavailable"
                    )
                context = {
                    "schema_ref": "meta-research/companion-context/v1",
                    "scope_ref": row.scope_ref,
                }
            else:
                context = self._context_resolver(row.scope_ref, view_context)
            context = _document(
                context,
                "companion_context_invalid",
                max_bytes=COMPANION_CONTEXT_MAX_BYTES,
            )
            _reject_secret_content(context)
            quest_ref = context.get("quest_ref")
            runtime_binding = getattr(
                self._drafting_provider, "runtime_binding", None
            )
            if (
                self._agent_runtime is not None
                and isinstance(quest_ref, str)
                and quest_ref
                and callable(runtime_binding)
            ):
                binding = runtime_binding()
                binding_document = getattr(binding, "as_dict", None)
                if (
                    not callable(binding_document)
                    or protection_effect.attempt_ref is None
                    or protection_effect.fence_ref is None
                ):
                    raise OwnerConflict("external_root_task_scope_invalid")
                root_runtime_scope = {
                    "quest_ref": quest_ref,
                    "run_ref": protection_effect.operation_ref,
                    "attempt_ref": protection_effect.attempt_ref,
                    "root_session_ref": str(row.session_ref),
                    "fence_ref": protection_effect.fence_ref,
                    "runtime_binding_hash": canonical_hash(binding_document()),
                    "generation": attempt_count,
                }
                registered = self._agent_runtime.register_external_root_task_scope(
                    root_kind="companion",
                    root_runtime_scope=root_runtime_scope,
                )
                if registered.get("status") == "suspended":
                    return False
                control_revision = registered.get("control_revision")
                if (
                    row.assistant_status == "processing"
                    and (row.native_session_ref or row.generation_native_session_ref) is not None
                    and registered.get("status") == "running"
                    and isinstance(control_revision, int)
                    and not isinstance(control_revision, bool)
                    and control_revision > 1
                ):
                    continuation_control_revision = control_revision
                    provider_job_ref = _companion_continuation_job_ref(
                        str(row.interaction_ref), control_revision
                    )
            native_ref = row.native_session_ref or row.generation_native_session_ref
            with self._database.read() as connection:
                has_completed_in_gen = (
                    connection.execute(
                        text(
                            "SELECT 1 FROM hc_companion_turns "
                            "WHERE session_ref = :session_ref "
                            "AND native_session_generation = :generation "
                            "AND assistant_status = 'completed' LIMIT 1"
                        ),
                        {
                            "session_ref": row.session_ref,
                            "generation": int(row.native_session_generation),
                        },
                    ).first()
                    is not None
                )
            is_initial_turn = (native_ref is None) or (not has_completed_in_gen)
            rg_overview: dict[str, object] | None = None
            if (
                is_initial_turn
                and isinstance(quest_ref, str)
                and quest_ref
                and self._rg_overview_builder is not None
            ):
                cur_q = context.get("current_question")
                cur_q_ref = (
                    cur_q.get("question_ref")
                    if isinstance(cur_q, dict) and isinstance(cur_q.get("question_ref"), str)
                    else None
                )
                rg_overview = self._rg_overview_builder(
                    quest_ref=quest_ref,
                    current_question_ref=cur_q_ref,
                )
            side_init_payload: dict[str, object] | None = None
            if is_side and is_initial_turn and getattr(row, "parent_session_ref", None):
                side_init_payload = self._build_side_seed_context(
                    str(row.scope_ref),
                    str(row.parent_session_ref),
                )
                if (
                    native_ref is None
                    and isinstance(side_init_payload.get("native_session_ref"), str)
                    and side_init_payload["native_session_ref"]
                ):
                    native_ref = cast(str, side_init_payload["native_session_ref"])
            turn_delivered_snapshot_ref: str | None = None
            writing_snapshot_update: dict[str, object] | None = None
            active_snapshot_manifest_for_replacement: dict[str, object] | None = None
            if str(getattr(row, "session_kind", "assistant")) in {"writing", "side"}:
                from meta_research.companion_writing import diff_writing_snapshots

                with self._database.read() as connection:
                    self_snap_row = connection.execute(
                        text(
                            "SELECT writing_snapshot_ref, writing_snapshot_delivered_ref "
                            "FROM hc_companion_sessions WHERE session_ref = :session_ref LIMIT 1"
                        ),
                        {"session_ref": row.session_ref},
                    ).first()
                    delivered_snap_ref = (
                        None if self_snap_row is None else self_snap_row.writing_snapshot_delivered_ref
                    )
                    if is_side and getattr(row, "parent_session_ref", None):
                        owner_snap_row = connection.execute(
                            text(
                                "SELECT writing_snapshot_ref FROM hc_companion_sessions "
                                "WHERE session_ref = :parent_ref LIMIT 1"
                            ),
                            {"parent_ref": row.parent_session_ref},
                        ).first()
                        active_snap_ref = (
                            None if owner_snap_row is None else owner_snap_row.writing_snapshot_ref
                        )
                    else:
                        active_snap_ref = (
                            None if self_snap_row is None else self_snap_row.writing_snapshot_ref
                        )
                    if isinstance(active_snap_ref, str) and active_snap_ref:
                        turn_delivered_snapshot_ref = active_snap_ref
                        if delivered_snap_ref != active_snap_ref:
                            active_manifest = self._load_writing_snapshot_manifest(
                                connection, active_snap_ref
                            )
                            delivered_manifest = self._load_writing_snapshot_manifest(
                                connection, delivered_snap_ref
                            )
                            if active_manifest is not None:
                                if not is_initial_turn:
                                    writing_snapshot_update = diff_writing_snapshots(
                                        delivered_manifest, active_manifest
                                    )
                                elif not is_side and delivered_manifest is not None:
                                    active_snapshot_manifest_for_replacement = active_manifest
                                    writing_snapshot_update = diff_writing_snapshots(
                                        delivered_manifest, active_manifest
                                    )
            draft: dict[str, object] = {
                "interaction_kind": "conversation",
                "scope_ref": row.scope_ref,
                "authoritative_effect": False,
                "current_context": context,
                "native_session_generation": int(row.native_session_generation),
                "selected_guidance": _turn_guidance_options(row) or {"strength": 3, "work_materials": None},
            }
            if writing_snapshot_update is not None:
                draft["writing_snapshot_update"] = writing_snapshot_update
            if active_snapshot_manifest_for_replacement is not None:
                draft["writing_snapshot"] = active_snapshot_manifest_for_replacement
            if (
                not is_side
                and is_initial_turn
                and getattr(row, "forked_from_session_ref", None)
                and int(row.native_session_generation) > 1
            ):
                forked_history = self._build_forked_side_history(
                    str(row.session_ref),
                    int(row.native_session_generation),
                )
                if forked_history:
                    draft["forked_side_history"] = forked_history
            request = IntentTurnRequest(
                initialization_id=row.scope_ref,
                draft_revision=0,
                draft_hash=canonical_hash(draft),
                draft=draft,
                message=row.message,
                native_session_ref=native_ref,
                job_ref=provider_job_ref,
                root_runtime_scope=root_runtime_scope,
                creation_context_kind="companion_conversation",
                creation_context_ref=str(row.scope_ref),
                root_session_ref=str(row.session_ref),
                rg_overview=rg_overview,
                is_initial_generation_turn=is_initial_turn,
                read_only=is_side,
                side_init=side_init_payload,
                output_directory=session_output_dir,
            )
            result = self._drafting_provider.reply(request)
            reply = _text(
                result.reply,
                "companion_reply_invalid",
                INTENT_REPLY_MAX_LENGTH,
            )
            _reject_secret_content(reply)
            native_session_ref = _text(
                result.native_session_ref,
                "companion_native_session_invalid",
                256,
            )
            adapter_kind = _text(
                result.adapter_kind, "companion_adapter_kind_invalid", 64
            )
            _reject_secret_content(
                {
                    "native_session_ref": native_session_ref,
                    "adapter_kind": adapter_kind,
                }
            )
            agent_proposal = None if is_side else getattr(result, "agent_proposal", None)
            if agent_proposal is not None:
                agent_proposal = _document(
                    agent_proposal, "agent_proposal_invalid"
                )
                if agent_proposal.get("proposal_kind") == "soft_constraint":
                    selected = _turn_guidance_options(row) or {"strength": 3, "work_materials": None}
                    # The turn retains the human's request. A proposal may be a
                    # complete draft prepared from it; only explicit review and
                    # confirmation can adopt that draft as research guidance.
                    agent_proposal = {**agent_proposal, **selected}
                _reject_secret_content(agent_proposal)
            with self._database.read() as connection:
                reused = connection.execute(
                    text(
                        "SELECT generation FROM hc_companion_native_sessions "
                        "WHERE session_ref=:session_ref AND native_session_ref=:native_session_ref "
                        "AND generation!=:generation"
                    ),
                    {
                        "session_ref": row.session_ref,
                        "generation": int(row.native_session_generation),
                        "native_session_ref": native_session_ref,
                    },
                ).first()
                if reused is not None:
                    raise OwnerConflict("companion_native_session_reused")
            if root_runtime_scope is not None:
                assert self._agent_runtime is not None
                registered = self._agent_runtime.register_external_root_task_scope(
                    root_kind="companion",
                    root_runtime_scope=root_runtime_scope,
                )
                if registered.get("status") == "suspended":
                    with self._database.fenced_write() as connection:
                        self._checkpoint_companion_native(connection, row, native_session_ref)
                    finish_job = getattr(
                        self._drafting_provider, "finish_job", None
                    )
                    if callable(finish_job):
                        finish_job(provider_job_ref)
                    return False
        except (DraftingUnavailable, OSError, OwnerConflict, ValueError) as error:
            reason_code = (
                error.code
                if isinstance(error, (DraftingUnavailable, OwnerConflict))
                else "companion_provider_unavailable"
            )
            error_session_ref = getattr(error, "native_session_ref", None)
            if (
                isinstance(error_session_ref, str)
                and error_session_ref
                and root_runtime_scope is not None
            ):
                assert self._agent_runtime is not None
                registered = self._agent_runtime.register_external_root_task_scope(
                    root_kind="companion",
                    root_runtime_scope=root_runtime_scope,
                )
                if registered.get("status") == "suspended":
                    native_session_ref = _text(
                        error_session_ref,
                        "companion_native_session_invalid",
                        256,
                    )
                    _reject_secret_content(native_session_ref)
                    with self._database.write() as connection:
                        self._checkpoint_companion_native(connection, row, native_session_ref)
                    finish_job = getattr(
                        self._drafting_provider, "finish_job", None
                    )
                    if callable(finish_job):
                        finish_job(provider_job_ref)
                    return False
            outcome_unknown = _companion_provider_outcome_unknown(reason_code)
            if (
                isinstance(error, OwnerConflict)
                and error.code == "external_root_task_scope_suspended"
            ):
                return False
            if root_runtime_scope is not None and not outcome_unknown:
                assert self._agent_runtime is not None
                try:
                    self._agent_runtime.complete_external_root_task_scope(
                        root_kind="companion",
                        root_runtime_scope=root_runtime_scope,
                    )
                except OwnerConflict as completion_error:
                    if (
                        completion_error.code
                        == "external_root_task_scope_suspended"
                    ):
                        return False
                    raise
            now_ts = time.time()
            next_retry_count = int(getattr(row, "retry_count", 0) or 0) + (1 if outcome_unknown else 0)
            if outcome_unknown:
                base_delay, max_delay = companion_retry_config()
                delay = min(
                    base_delay * (2 ** min(max(0, next_retry_count - 1), 30)),
                    max_delay,
                )
                next_retry_at: float | None = clamp_retry_deadline(
                    now_ts + delay,
                    now=now_ts,
                    max_delay_seconds=max_delay,
                )
            else:
                next_retry_at = None
            first_unknown_transition = outcome_unknown and int(getattr(row, "retry_count", 0) or 0) == 0
            with self._database.write() as connection:
                transitioned = connection.execute(
                    text(
                        "UPDATE hc_companion_turns SET assistant_status = :status, "
                        "reason_code = :stored_reason_code, retry_count = :retry_count, "
                        "next_retry_at = :next_retry_at, updated_at = :now WHERE "
                        "interaction_ref = :interaction_ref AND assistant_status = "
                        "'processing'"
                    ),
                    {
                        "interaction_ref": row.interaction_ref,
                        "status": "processing" if outcome_unknown else "failed",
                        "stored_reason_code": reason_code,
                        "retry_count": next_retry_count,
                        "next_retry_at": next_retry_at,
                        "now": now_ts,
                    },
                )
                if not transitioned.rowcount:
                    return False
                if outcome_unknown:
                    if first_unknown_transition:
                        connection.execute(
                            text(
                                "UPDATE human_collaboration_state SET revision = "
                                "revision + 1 WHERE singleton = 'owner'"
                            )
                        )
                        self._feed.record(
                            connection,
                            "human_collaboration.companion_reply_reconciliation_required",
                            {
                                "interaction_ref": row.interaction_ref,
                                "reason_code": reason_code,
                            },
                        )
                    boundary = None
                else:
                    self._finish_companion_turn(
                        connection,
                        row.interaction_ref,
                        "human_collaboration.companion_reply_failed",
                    )
                    boundary = self._record_companion_runtime_boundary(
                        connection,
                        effect=protection_effect,
                        interaction_ref=str(row.interaction_ref),
                        attempt_count=attempt_count,
                    )
            if boundary is not None:
                self._finish_companion_runtime_boundary(boundary)
            finish_job = getattr(self._drafting_provider, "finish_job", None)
            if callable(finish_job) and not outcome_unknown:
                finish_job(provider_job_ref)
            return not outcome_unknown
        aborted_closed_boundary = None
        with self._database.fenced_write() as connection:
            current = connection.execute(
                text(
                    "SELECT turns.assistant_status, sessions.native_session_generation, "
                    "sessions.status AS session_status "
                    "FROM hc_companion_turns turns "
                    "JOIN hc_companion_sessions sessions USING(session_ref) "
                    "WHERE interaction_ref=:interaction_ref"
                ),
                {"interaction_ref": row.interaction_ref},
            ).one()
            if current.session_status != "open":
                if current.assistant_status == "processing":
                    connection.execute(
                        text(
                            "UPDATE hc_companion_turns SET assistant_status = 'failed', "
                            "reason_code = 'side_session_cleared', next_retry_at = NULL, "
                            "updated_at = :now WHERE interaction_ref = :interaction_ref "
                            "AND assistant_status = 'processing'"
                        ),
                        {"interaction_ref": row.interaction_ref, "now": time.time()},
                    )
                    self._finish_companion_turn(
                        connection,
                        row.interaction_ref,
                        "human_collaboration.companion_reply_failed",
                    )
                    aborted_closed_boundary = self._record_companion_runtime_boundary(
                        connection,
                        effect=protection_effect,
                        interaction_ref=str(row.interaction_ref),
                        attempt_count=attempt_count,
                    )
                current = None
            elif (
                current.assistant_status != "processing"
                or int(current.native_session_generation) != int(row.native_session_generation)
            ):
                return False
            else:
                self._checkpoint_companion_native(connection, row, native_session_ref)
                updated = connection.execute(
                    text(
                        "UPDATE hc_companion_turns SET assistant_status = 'completed', "
                        "assistant_content = :reply, assistant_content_hash = "
                        ":reply_hash, adapter_kind = :adapter_kind, reason_code = NULL, "
                        "next_retry_at = NULL, "
                        "updated_at = :now WHERE interaction_ref = :interaction_ref AND "
                        "assistant_status = 'processing'"
                    ),
                    {
                        "interaction_ref": row.interaction_ref,
                        "reply": reply,
                        "reply_hash": canonical_hash(reply),
                        "adapter_kind": adapter_kind,
                        "now": time.time(),
                    },
                )
                if not updated.rowcount:
                    return False
                if turn_delivered_snapshot_ref is not None:
                    connection.execute(
                        text(
                            "UPDATE hc_companion_sessions "
                            "SET writing_snapshot_delivered_ref = :snap_ref "
                            "WHERE session_ref = :session_ref"
                        ),
                        {
                            "snap_ref": turn_delivered_snapshot_ref,
                            "session_ref": row.session_ref,
                        },
                    )
                    self._prune_unreferenced_writing_snapshots(connection)
                self._finish_companion_turn(
                    connection,
                    row.interaction_ref,
                    "human_collaboration.companion_reply_recorded",
                )
                if agent_proposal is not None and not is_side:
                    proposal_idempotency_key = (
                        f"companion-agent-proposal:{row.interaction_ref}"
                    )
                    proposal_command_hash = canonical_hash(
                        {
                            "command": "record_agent_proposal",
                            "scope_ref": row.scope_ref,
                            "proposal": agent_proposal,
                            "source_interaction_ref": row.interaction_ref,
                        }
                    )
                    replay = _collaboration_command(
                        connection,
                        proposal_idempotency_key,
                        "agent_proposal",
                        proposal_command_hash,
                    )
                    if replay is None:
                        proposal_ref = new_ref("agent_proposal")
                        now = time.time()
                        connection.execute(
                            text(
                                "INSERT INTO hc_agent_proposals (proposal_ref, scope_ref, "
                                "proposal_json, proposal_hash, status, idempotency_key, "
                                "command_hash, created_at) VALUES (:proposal_ref, "
                                ":scope_ref, :proposal_json, :proposal_hash, 'proposed', "
                                ":idempotency_key, :command_hash, :now)"
                            ),
                            {
                                "proposal_ref": proposal_ref,
                                "scope_ref": row.scope_ref,
                                "proposal_json": canonical_json(agent_proposal),
                                "proposal_hash": canonical_hash(agent_proposal),
                                "idempotency_key": proposal_idempotency_key,
                                "command_hash": proposal_command_hash,
                                "now": now,
                            },
                        )
                        _record_collaboration_command(
                            connection,
                            proposal_idempotency_key,
                            "agent_proposal",
                            proposal_command_hash,
                            proposal_ref,
                        )
                        self._feed.record(
                            connection,
                            "human_collaboration.agent_proposal_recorded",
                            {
                                "proposal_ref": proposal_ref,
                                "scope_ref": row.scope_ref,
                                "source_interaction_ref": row.interaction_ref,
                            },
                        )
                boundary = self._record_companion_runtime_boundary(
                    connection,
                    effect=protection_effect,
                    interaction_ref=str(row.interaction_ref),
                    attempt_count=attempt_count,
                )
        if current is None:
            if root_runtime_scope is not None:
                assert self._agent_runtime is not None
                try:
                    self._agent_runtime.complete_external_root_task_scope(
                        root_kind="companion",
                        root_runtime_scope=root_runtime_scope,
                    )
                except OwnerConflict:
                    pass
            if aborted_closed_boundary is not None:
                self._finish_companion_runtime_boundary(aborted_closed_boundary)
            finish_job = getattr(self._drafting_provider, "finish_job", None)
            if callable(finish_job):
                finish_job(provider_job_ref)
            return False
        if root_runtime_scope is not None:
            assert self._agent_runtime is not None
            self._agent_runtime.complete_external_root_task_scope(
                root_kind="companion",
                root_runtime_scope=root_runtime_scope,
            )
        self._finish_companion_runtime_boundary(boundary)
        finish_job = getattr(self._drafting_provider, "finish_job", None)
        if callable(finish_job):
            finish_job(provider_job_ref)
        return True

    def _checkpoint_companion_native(self, connection, turn, native_session_ref: str) -> None:
        """A replay may retain its own native identity, never replace a newer generation."""
        parameters = {"session_ref": turn.session_ref,
            "generation": int(turn.native_session_generation), "native_session_ref": native_session_ref,
            "interaction_ref": turn.interaction_ref, "now": time.time()}
        reused = connection.execute(text(
            "SELECT generation FROM hc_companion_native_sessions WHERE session_ref=:session_ref "
            "AND native_session_ref=:native_session_ref AND generation!=:generation"), parameters).first()
        if reused is not None:
            raise OwnerConflict("companion_native_session_reused")
        updated = connection.execute(text(
            "UPDATE hc_companion_sessions SET native_session_ref=:native_session_ref, updated_at=:now "
            "WHERE session_ref=:session_ref AND status='open' AND native_session_generation=:generation "
            "AND (native_session_ref IS NULL OR native_session_ref=:native_session_ref) "
            "AND EXISTS (SELECT 1 FROM hc_companion_turns WHERE interaction_ref=:interaction_ref "
            "AND assistant_status='processing' AND native_session_generation=:generation)"), parameters)
        if not updated.rowcount:
            raise OwnerConflict("companion_native_session_stale")
        connection.execute(text(
            "UPDATE hc_companion_native_sessions SET native_session_ref=:native_session_ref "
            "WHERE session_ref=:session_ref AND generation=:generation"), parameters)
        connection.execute(text(
            "UPDATE hc_companion_turns SET native_session_ref=:native_session_ref "
            "WHERE interaction_ref=:interaction_ref AND native_session_generation=:generation"), parameters)

    def _recover_completed_companion_root_scope(self) -> bool:
        if self._agent_runtime is None:
            return False
        with self._in_flight_lock:
            exclude_interactions = tuple(sorted(self._in_flight_interactions))
        params: dict[str, object] = {}
        exclude_sql = ""
        if exclude_interactions:
            placeholders = []
            for idx, val in enumerate(exclude_interactions):
                key = f"ex_r_{idx}"
                params[key] = val
                placeholders.append(f":{key}")
            exclude_sql = f"AND turns.interaction_ref NOT IN ({', '.join(placeholders)}) "
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT turns.interaction_ref, turns.attempt_count, "
                    "sessions.scope_ref, controls.quest_ref, controls.attempt_ref, "
                    "controls.root_session_ref, controls.fence_ref, "
                    "controls.runtime_binding_hash, controls.attempt_generation, "
                    "controls.control_revision "
                    "FROM hc_companion_turns AS turns JOIN hc_companion_sessions AS "
                    "sessions ON sessions.session_ref = turns.session_ref JOIN "
                    "ar_run_controls AS controls ON controls.run_ref = "
                    "turns.interaction_ref AND controls.run_kind = 'companion' AND "
                    "controls.root_session_ref = sessions.session_ref WHERE "
                    "turns.assistant_status = 'completed' AND controls.status = "
                    "'running' AND controls.attempt_generation = "
                    f"turns.attempt_count {exclude_sql}ORDER BY turns.updated_at LIMIT 1"
                ),
                params,
            ).first()
        if row is None:
            return False
        root_runtime_scope = {
            "quest_ref": str(row.quest_ref),
            "run_ref": str(row.interaction_ref),
            "attempt_ref": str(row.attempt_ref),
            "root_session_ref": str(row.root_session_ref),
            "fence_ref": str(row.fence_ref),
            "runtime_binding_hash": str(row.runtime_binding_hash),
            "generation": int(row.attempt_generation),
        }
        self._agent_runtime.complete_external_root_task_scope(
            root_kind="companion",
            root_runtime_scope=root_runtime_scope,
        )
        attempt_count = int(row.attempt_count)
        effect = _companion_runtime_effect(
            scope_ref=str(row.scope_ref),
            interaction_ref=str(row.interaction_ref),
            attempt_count=attempt_count,
            job_ref=_companion_operation_ref(str(row.interaction_ref)),
        )
        with self._database.write() as connection:
            boundaries = self._record_companion_runtime_boundary(
                connection,
                effect=effect,
                interaction_ref=str(row.interaction_ref),
                attempt_count=attempt_count,
            )
        self._finish_companion_runtime_boundary(boundaries)
        finish_job = getattr(self._drafting_provider, "finish_job", None)
        if callable(finish_job):
            provider_job_ref = _companion_operation_ref(str(row.interaction_ref))
            control_revision = int(row.control_revision)
            if control_revision > 1:
                provider_job_ref = _companion_continuation_job_ref(
                    str(row.interaction_ref), control_revision
                )
            finish_job(provider_job_ref)
        return True

    def _finish_companion_turn(
        self, connection, interaction_ref: str, event_type: str
    ) -> None:
        connection.execute(
            text(
                "UPDATE human_collaboration_state SET revision = revision + 1, "
                "pending_companion_turn_count = CASE WHEN "
                "pending_companion_turn_count > 0 THEN pending_companion_turn_count - 1 "
                "ELSE 0 END WHERE singleton = 'owner'"
            )
        )
        self._feed.record(
            connection, event_type, {"interaction_ref": interaction_ref}
        )

    def _record_companion_runtime_boundary(
        self,
        connection,
        *,
        effect: RuntimeEffectIdentity,
        interaction_ref: str,
        attempt_count: int,
    ) -> tuple[tuple[str, RuntimeBoundary, str | None], ...]:
        if self._runtime_protection is None:
            return ()
        turn = connection.execute(
            text(
                "SELECT * FROM hc_companion_turns WHERE interaction_ref = "
                ":interaction_ref"
            ),
            {"interaction_ref": interaction_ref},
        ).first()
        if (
            turn is None
            or int(turn.attempt_count) != attempt_count
            or turn.assistant_status not in {"completed", "failed"}
        ):
            raise OwnerConflict("companion_runtime_boundary_invalid")
        terminal_evidence = {
            "interaction_ref": interaction_ref,
            "session_ref": str(turn.session_ref),
            "attempt_count": attempt_count,
            "assistant_status": str(turn.assistant_status),
            "message_hash": str(turn.message_hash),
            "assistant_content_hash": turn.assistant_content_hash,
            "adapter_kind": turn.adapter_kind,
            "reason_code": turn.reason_code,
            "operation_ref": effect.operation_ref,
        }
        owner_evidence_ref = "companion_terminal_" + canonical_hash(
            terminal_evidence
        )
        record_runtime_boundary(
            connection,
            identity=effect,
            boundary="terminal",
            owner_evidence_ref=owner_evidence_ref,
        )
        boundaries: list[tuple[str, RuntimeBoundary, str | None]] = [
            (effect.responsibility_ref, "terminal", None)
        ]
        for predecessor_attempt in range(1, attempt_count):
            predecessor = _companion_runtime_effect(
                scope_ref=effect.root_run_ref,
                interaction_ref=interaction_ref,
                attempt_count=predecessor_attempt,
                job_ref=effect.operation_ref,
            )
            predecessor_state = connection.execute(
                text(
                    "SELECT status, boundary FROM "
                    "ar_execution_responsibilities WHERE responsibility_ref = "
                    ":responsibility_ref"
                ),
                {"responsibility_ref": predecessor.responsibility_ref},
            ).first()
            if predecessor_state is None or predecessor_state.status == "finished":
                continue
            try:
                record_runtime_boundary(
                    connection,
                    identity=predecessor,
                    boundary="permanent_fence",
                    owner_evidence_ref="companion_reconciled_"
                    + canonical_hash(
                        {
                            "operation_ref": effect.operation_ref,
                            "terminal_owner_evidence_ref": owner_evidence_ref,
                            "predecessor_responsibility_ref": (
                                predecessor.responsibility_ref
                            ),
                            "resolved_attempt": attempt_count,
                            "predecessor_attempt": predecessor_attempt,
                        }
                    ),
                )
            except RuntimeProtectionUnavailable as error:
                if error.code != "runtime_responsibility_not_found":
                    raise
            else:
                boundaries.append(
                    (predecessor.responsibility_ref, "permanent_fence", None)
                )
        return tuple(boundaries)

    def _finish_companion_runtime_boundary(
        self,
        boundaries: tuple[tuple[str, RuntimeBoundary, str | None], ...],
    ) -> None:
        if self._runtime_protection is None:
            return
        for responsibility_ref, boundary, checkpoint_ref in boundaries:
            self._runtime_protection.finish(
                responsibility_ref,
                boundary=boundary,
                checkpoint_ref=checkpoint_ref,
            )

    def query_companion_session(self, session_ref: str) -> dict[str, object] | None:
        with self._database.read() as connection:
            session = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions WHERE session_ref = :session_ref"
                ),
                {"session_ref": session_ref},
            ).first()
            if session is None:
                return None
            turns = connection.execute(
                text(
                    "SELECT turns.*, sessions.scope_ref FROM hc_companion_turns AS turns "
                    "JOIN hc_companion_sessions AS sessions ON sessions.session_ref = turns.session_ref "
                    "WHERE turns.session_ref = :session_ref ORDER BY turns.ordinal"
                ),
                {"session_ref": session_ref},
            ).all()
            native_sessions = connection.execute(
                text(
                    "SELECT generation, native_session_ref, created_at "
                    "FROM hc_companion_native_sessions "
                    "WHERE session_ref = :session_ref ORDER BY generation"
                ),
                {"session_ref": session_ref},
            ).all()
            summary = self._build_session_summary(connection, session)
        return {
            **summary,
            "native_sessions": [
                {
                    "generation": int(item.generation),
                    "native_session_ref": item.native_session_ref,
                    "created_at": float(item.created_at),
                }
                for item in native_sessions
            ],
            "turns": [_public_turn(item) for item in turns],
        }

    def has_companion_writing_credential_binding(
        self,
        scope_ref: str,
        api_key_ref: str,
        endpoint: str,
        model: str,
        *,
        session_ref: str | None = None,
    ) -> bool:
        params: dict[str, object] = {
            "scope": scope_ref,
            "ref": api_key_ref,
            "endpoint": endpoint,
            "model": model,
        }
        session_clause = ""
        if session_ref is not None:
            session_clause = "AND sessions.session_ref = :session_ref "
            params["session_ref"] = session_ref
        with self._database.read() as connection:
            from_turn = connection.execute(
                text(
                    "SELECT 1 FROM hc_companion_turns turns JOIN hc_companion_sessions sessions "
                    "ON sessions.session_ref=turns.session_ref WHERE sessions.scope_ref=:scope "
                    f"{session_clause}"
                    "AND sessions.session_kind != 'side' "
                    "AND json_extract(turns.writing_model_json, '$.kind')='task_api' "
                    "AND json_extract(turns.writing_model_json, '$.api_key_ref')=:ref "
                    "AND json_extract(turns.writing_model_json, '$.endpoint')=:endpoint "
                    "AND json_extract(turns.writing_model_json, '$.model')=:model LIMIT 1"
                ),
                params,
            ).first()
            if from_turn is not None:
                return True
            from_session = connection.execute(
                text(
                    "SELECT 1 FROM hc_companion_sessions sessions WHERE sessions.scope_ref=:scope "
                    f"{session_clause}"
                    "AND sessions.session_kind != 'side' "
                    "AND json_extract(sessions.writing_config_json, '$.model.kind')='task_api' "
                    "AND json_extract(sessions.writing_config_json, '$.model.api_key_ref')=:ref "
                    "AND json_extract(sessions.writing_config_json, '$.model.endpoint')=:endpoint "
                    "AND json_extract(sessions.writing_config_json, '$.model.model')=:model LIMIT 1"
                ),
                params,
            ).first()
            return from_session is not None

    def query_companion_writing_model(self, interaction_ref: str) -> dict[str, object] | None:
        # Side threads are strictly read-only and never invoke external writing models.
        # Formal turns resolve their writing model within their own (session_ref, generation),
        # falling back to session-level writing_config_json (e.g. after /fork promotion).
        with self._database.read() as connection:
            meta = connection.execute(
                text(
                    "SELECT sessions.session_kind, sessions.writing_config_json "
                    "FROM hc_companion_turns current "
                    "JOIN hc_companion_sessions sessions ON sessions.session_ref = current.session_ref "
                    "WHERE current.interaction_ref = :ref"
                ),
                {"ref": interaction_ref},
            ).first()
            if meta is None or meta.session_kind == "side":
                return None
            row = connection.execute(
                text(
                    "SELECT original.writing_model_json FROM hc_companion_turns current "
                    "JOIN hc_companion_turns original ON original.session_ref=current.session_ref "
                    "AND original.native_session_generation=current.native_session_generation "
                    "AND original.ordinal<=current.ordinal WHERE current.interaction_ref=:ref "
                    "AND original.writing_model_json IS NOT NULL ORDER BY original.ordinal DESC LIMIT 1"
                ),
                {"ref": interaction_ref},
            ).first()
            if row is not None:
                return decoded_object(row.writing_model_json)
            cfg = _decode_writing_config(meta.writing_config_json)
            if isinstance(cfg, dict) and isinstance(cfg.get("model"), dict):
                return cast(dict[str, object], cfg["model"])
            return None

    def query_companion(
        self, scope_ref: str, *, session_ref: str | None = None
    ) -> dict[str, object]:
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        with self._database.read() as connection:
            if session_ref is not None:
                session = connection.execute(
                    text(
                        "SELECT * FROM hc_companion_sessions "
                        "WHERE session_ref = :session_ref AND scope_ref = :scope_ref"
                    ),
                    {"session_ref": session_ref, "scope_ref": scope_ref},
                ).first()
            else:
                session = self._primary_session_row(connection, scope_ref)
                if session is None:
                    session = connection.execute(
                        text(
                            "SELECT * FROM hc_companion_sessions "
                            "WHERE scope_ref = :scope_ref AND session_kind != 'side' "
                            "ORDER BY status = 'open' DESC, updated_at DESC, created_at DESC LIMIT 1"
                        ),
                        {"scope_ref": scope_ref},
                    ).first()
            turns = (
                []
                if session is None
                else connection.execute(
                    text(
                        "SELECT turns.*, sessions.scope_ref FROM hc_companion_turns AS turns "
                        "JOIN hc_companion_sessions AS sessions ON sessions.session_ref = turns.session_ref "
                        "WHERE turns.session_ref = :session_ref ORDER BY turns.ordinal"
                    ),
                    {"session_ref": session.session_ref},
                ).all()
            )
            native_sessions = (
                []
                if session is None
                else connection.execute(
                    text(
                        "SELECT generation,native_session_ref,created_at FROM hc_companion_native_sessions "
                        "WHERE session_ref=:session_ref ORDER BY generation"
                    ),
                    {"session_ref": session.session_ref},
                ).all()
            )
            open_rows = connection.execute(
                text(
                    "SELECT * FROM hc_companion_sessions "
                    "WHERE scope_ref = :scope_ref AND session_kind != 'side' AND status = 'open' "
                    "ORDER BY is_primary DESC, updated_at DESC, created_at DESC, session_ref DESC"
                ),
                {"scope_ref": scope_ref},
            ).all()
            session_summaries = [
                self._build_session_summary(connection, item) for item in open_rows
            ]
        busy = any(turn.assistant_status in {"queued", "processing"} for turn in turns)
        return {
            "scope_ref": scope_ref,
            "session_ref": None if session is None else session.session_ref,
            "session_kind": "assistant" if session is None else str(session.session_kind),
            "title": None if session is None else session.title,
            "status": "ready" if session is None else session.status,
            "native_session_generation": 1 if session is None else int(session.native_session_generation),
            "native_session_ref": None if session is None else session.native_session_ref,
            "can_start_new_session": not busy,
            "switch_block_reason": "companion_session_busy" if busy else None,
            "native_sessions": [
                {
                    "generation": int(item.generation),
                    "native_session_ref": item.native_session_ref,
                    "created_at": float(item.created_at),
                }
                for item in native_sessions
            ],
            "turns": [_public_turn(item) for item in turns],
            "sessions": session_summaries,
        }

    def query_companion_reply(
        self, scope_ref: str, interaction_ref: str
    ) -> dict[str, object]:
        """Observe an in-flight reply without making it an accepted Owner fact."""
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT turns.*, sessions.scope_ref, controls.control_revision "
                    "FROM hc_companion_turns AS turns JOIN hc_companion_sessions AS "
                    "sessions ON sessions.session_ref = turns.session_ref LEFT JOIN "
                    "ar_run_controls AS controls ON controls.run_ref = "
                    "turns.interaction_ref AND controls.run_kind = 'companion' AND "
                    "controls.root_session_ref = sessions.session_ref AND "
                    "controls.attempt_generation = turns.attempt_count WHERE "
                    "turns.interaction_ref = :interaction_ref AND "
                    "sessions.scope_ref = :scope_ref"
                ),
                {"interaction_ref": interaction_ref, "scope_ref": scope_ref},
            ).first()
        if row is None:
            raise OwnerConflict("companion_interaction_not_found")
        turn = _public_turn(row)
        status = str(turn["assistant_status"])
        content = turn["assistant_content"] if status == "completed" else ""
        observe = getattr(self._drafting_provider, "observe_reply", None)
        if status == "processing" and callable(observe):
            job_ref = _companion_operation_ref(interaction_ref)
            if row.control_revision is not None and int(row.control_revision) > 1:
                job_ref = _companion_continuation_job_ref(
                    interaction_ref, int(row.control_revision)
                )
            content = observe(job_ref)
        return {"turn_ref": interaction_ref, "status": status, "text": content or ""}

    def query_projection(
        self, scope_refs: tuple[str, ...]
    ) -> dict[str, list[dict[str, object]]]:
        """Return a bounded public view for the selected collaboration scopes."""

        if not scope_refs or len(scope_refs) > 101:
            raise OwnerConflict("collaboration_projection_scope_invalid")
        scopes = tuple(
            dict.fromkeys(
                _scope_ref(item, "collaboration_projection_scope_invalid")
                for item in scope_refs
            )
        )
        parameters = {f"scope_{index}": value for index, value in enumerate(scopes)}
        placeholders = ", ".join(f":scope_{index}" for index in range(len(scopes)))
        with self._database.read() as connection:
            proposal_refs = [
                row.proposal_ref
                for row in connection.execute(
                    text(
                        "SELECT proposal_ref FROM hc_agent_proposals WHERE scope_ref "
                        f"IN ({placeholders}) ORDER BY created_at, proposal_ref"
                    ),
                    parameters,
                ).all()
            ]
            constraint_refs = [
                row.constraint_ref
                for row in connection.execute(
                    text(
                        "SELECT constraint_ref FROM hc_soft_constraints WHERE "
                        f"scope_ref IN ({placeholders}) ORDER BY created_at, "
                        "constraint_ref"
                    ),
                    parameters,
                ).all()
            ]
            intent_ids = [
                row.intent_id
                for row in connection.execute(
                    text(
                        "SELECT intent_id FROM hc_command_intents WHERE scope_ref "
                        f"IN ({placeholders}) ORDER BY created_at DESC, "
                        "intent_id DESC LIMIT 100"
                    ),
                    parameters,
                ).all()
            ]
            authorization_refs = [
                row.authorization_ref
                for row in connection.execute(
                    text(
                        "SELECT authorization_ref FROM "
                        "hc_capability_authorizations WHERE is_current = 1 AND "
                        f"scope_ref IN ({placeholders}) ORDER BY created_at DESC, "
                        "authorization_ref DESC LIMIT 100"
                    ),
                    parameters,
                ).all()
            ]
        messages: list[dict[str, object]] = []
        with self._database.read() as connection:
            for scope_ref in scopes:
                # Bounded recent turns across non-side sessions (full per-session history
                # is fetched on demand via GET /api/v1/companion/sessions/{session_ref}/messages).
                rows = connection.execute(
                    text(
                        "SELECT turns.*, sessions.scope_ref, sessions.session_kind "
                        "FROM hc_companion_turns AS turns "
                        "JOIN hc_companion_sessions AS sessions ON sessions.session_ref = turns.session_ref "
                        "WHERE sessions.scope_ref = :scope_ref "
                        "AND sessions.session_kind != 'side' "
                        "ORDER BY turns.created_at DESC, turns.ordinal DESC "
                        "LIMIT :turn_limit"
                    ),
                    {"scope_ref": scope_ref, "turn_limit": _SNAPSHOT_COMPANION_TURN_LIMIT},
                ).all()
                ordered_rows = list(reversed(rows))
                kind_map = {str(r.session_ref): str(r.session_kind) for r in ordered_rows}
                turns = [_public_turn(item) for item in ordered_rows]
                messages.extend(
                    _flatten_turns_to_messages(
                        scope_ref,
                        turns,
                        session_kind_by_ref=kind_map,
                    )
                )
        return {
            "messages": messages,
            "soft_constraints": [
                self._query_soft_constraint(ref) for ref in constraint_refs
            ],
            "agent_proposals": [
                self._query_agent_proposal(ref) for ref in proposal_refs
            ],
            "commands": [self.query_command(intent_id) for intent_id in intent_ids],
            "authorizations": [
                self.query_authorization(ref) for ref in authorization_refs
            ],
        }

    def _query_turn(self, interaction_ref: str) -> dict[str, object]:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT turns.*, sessions.scope_ref FROM hc_companion_turns AS "
                    "turns JOIN hc_companion_sessions AS sessions ON "
                    "sessions.session_ref = turns.session_ref WHERE "
                    "turns.interaction_ref = :interaction_ref"
                ),
                {"interaction_ref": interaction_ref},
            ).first()
        if row is None:
            raise OwnerConflict("companion_interaction_not_found")
        return _public_turn(row)

    def record_agent_proposal(
        self,
        scope_ref: str,
        proposal: dict[str, object],
        idempotency_key: str,
    ) -> dict[str, object]:
        scope_ref = _scope_ref(scope_ref, "companion_scope_required")
        proposal = _document(proposal, "agent_proposal_invalid")
        _reject_secret_content(proposal)
        command_hash = canonical_hash(
            {"command": "record_agent_proposal", "scope_ref": scope_ref, "proposal": proposal}
        )
        _idempotency_key(idempotency_key)
        with self._database.write() as connection:
            replay = _collaboration_command(
                connection, idempotency_key, "agent_proposal", command_hash
            )
            if replay is None:
                proposal_ref = new_ref("agent_proposal")
                now = time.time()
                connection.execute(
                    text(
                        "INSERT INTO hc_agent_proposals (proposal_ref, scope_ref, "
                        "proposal_json, proposal_hash, status, idempotency_key, "
                        "command_hash, created_at) VALUES (:proposal_ref, :scope_ref, "
                        ":proposal_json, :proposal_hash, 'proposed', :idempotency_key, "
                        ":command_hash, :now)"
                    ),
                    {
                        "proposal_ref": proposal_ref,
                        "scope_ref": scope_ref,
                        "proposal_json": canonical_json(proposal),
                        "proposal_hash": canonical_hash(proposal),
                        "idempotency_key": idempotency_key,
                        "command_hash": command_hash,
                        "now": now,
                    },
                )
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "agent_proposal",
                    command_hash,
                    proposal_ref,
                )
                _advance_hc(
                    connection,
                    self._feed,
                    "human_collaboration.agent_proposal_recorded",
                    {"proposal_ref": proposal_ref, "scope_ref": scope_ref},
                )
            else:
                proposal_ref = replay
        return self._query_agent_proposal(proposal_ref)

    def _query_agent_proposal(self, proposal_ref: str) -> dict[str, object]:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM hc_agent_proposals WHERE proposal_ref = :proposal_ref"
                ),
                {"proposal_ref": proposal_ref},
            ).first()
        if row is None:
            raise OwnerConflict("agent_proposal_not_found")
        proposal = decoded_object(row.proposal_json)
        if canonical_hash(proposal) != row.proposal_hash:
            raise OwnerConflict("agent_proposal_invalid")
        return {
            "proposal_ref": row.proposal_ref,
            "scope_ref": row.scope_ref,
            "proposal": proposal,
            "proposal_hash": row.proposal_hash,
            "status": row.status,
            "authoritative_effect": False,
            "created_at": float(row.created_at),
        }

    def revise_agent_proposal(
        self, proposal_ref: str, *, expected_scope_ref: str,
        expected_proposal_hash: str, proposal: dict[str, object], idempotency_key: str,
    ) -> dict[str, object]:
        """Keep each reviewed version immutable and retire its previous confirmation."""
        proposal_ref = _text(proposal_ref, "agent_proposal_stale", 64)
        expected_scope_ref = _scope_ref(expected_scope_ref, "agent_proposal_stale")
        expected_proposal_hash = _expected_proposal_hash(expected_proposal_hash)
        proposal = _document(proposal, "agent_proposal_invalid")
        _reject_secret_content(proposal)
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash({"command": "revise_agent_proposal",
            "proposal_ref": proposal_ref, "expected_scope_ref": expected_scope_ref,
            "expected_proposal_hash": expected_proposal_hash, "proposal": proposal})
        with self._database.fenced_write() as connection:
            revised_ref = _collaboration_command(connection, idempotency_key,
                "agent_proposal_revision", command_hash)
            if revised_ref is None:
                row, _ = _proposal_for_conversion(connection, proposal_ref=proposal_ref,
                    expected_scope_ref=expected_scope_ref,
                    expected_proposal_hash=expected_proposal_hash)
                revised_ref = new_ref("agent_proposal")
                connection.execute(text(
                    "INSERT INTO hc_agent_proposals (proposal_ref,scope_ref,proposal_json,"
                    "proposal_hash,status,idempotency_key,command_hash,created_at) "
                    "VALUES (:ref,:scope,:proposal,:hash,'proposed',:key,:command,:now)"),
                    {"ref": revised_ref, "scope": expected_scope_ref,
                     "proposal": canonical_json(proposal), "hash": canonical_hash(proposal),
                     "key": idempotency_key, "command": command_hash, "now": time.time()})
                updated = connection.execute(text(
                    "UPDATE hc_agent_proposals SET status='dismissed' WHERE proposal_ref=:ref "
                    "AND status='proposed' AND proposal_hash=:hash"),
                    {"ref": row.proposal_ref, "hash": expected_proposal_hash})
                if updated.rowcount != 1:
                    raise OwnerConflict("agent_proposal_stale")
                _record_collaboration_command(connection, idempotency_key,
                    "agent_proposal_revision", command_hash, revised_ref)
                _advance_hc(connection, self._feed, "human_collaboration.agent_proposal_revised",
                    {"proposal_ref": revised_ref, "previous_proposal_ref": proposal_ref,
                     "scope_ref": expected_scope_ref})
        return self._query_agent_proposal(revised_ref)

    def submit_human_guidance(
        self, *, quest_ref: str, original_text: str, strength: int = 3,
        idempotency_key: str, work_materials=None, material_committer=None,
        semantic_scope: dict[str, object] | None = None,
    ) -> dict[str, object]:
        _idempotency_key(idempotency_key)
        raw_guidance: dict[str, object] = {"text": original_text}
        if semantic_scope is not None:
            from meta_research.human_guidance import normalize_guidance_scope
            raw_guidance["semantic_scope"] = normalize_guidance_scope(semantic_scope, quest_ref=quest_ref)
        guidance = _formal_guidance(raw_guidance, strength)
        scope_ref = "quest:" + _scope_ref(quest_ref, "guidance_quest_required")
        command_hash = canonical_hash({"scope_ref": scope_ref, "guidance": guidance,
            **({"work_materials": work_materials} if work_materials is not None else {})})
        with self._database.fenced_write() as connection:
            replay = _collaboration_command(
                connection, idempotency_key, "guidance_submit", command_hash,
            )
            if replay is not None:
                constraint_ref = replay
            else:
                if connection.execute(text(
                    "SELECT quest_ref FROM rg_quests WHERE quest_ref=:quest_ref"
                ), {"quest_ref": quest_ref}).first() is None:
                    raise OwnerConflict("guidance_quest_not_found")
                if semantic_scope is not None:
                    from meta_research.owners.human_guidance import validate_guidance_scope
                    validate_guidance_scope(connection, quest_ref, semantic_scope)
                constraint_ref = _create_formal_guidance(
                    connection, scope_ref=scope_ref, guidance=guidance,
                    strength=strength, source_proposal_ref=None,
                    idempotency_key=idempotency_key,
                )
                _record_collaboration_command(
                    connection, idempotency_key, "guidance_submit", command_hash, constraint_ref,
                )
                connection.execute(text(
                    "UPDATE human_collaboration_state SET revision=revision+1, "
                    "soft_constraint_count=soft_constraint_count+1 WHERE singleton='owner'"
                ))
                self._feed.record(connection, "human_collaboration.guidance_submitted", {
                    "constraint_ref": constraint_ref, "quest_ref": quest_ref,
                })
            if material_committer is not None:
                material_committer(connection, constraint_ref)
        return self._query_soft_constraint(constraint_ref)

    def convert_agent_proposal_to_soft_constraint(
        self,
        proposal_ref: str,
        *,
        expected_scope_ref: str,
        expected_proposal_hash: str,
        idempotency_key: str,
        strength: int = 3,
        material_committer=None,
        materialized_work_materials=None,
    ) -> dict[str, object]:
        _guidance_strength(strength)
        proposal_ref = _text(proposal_ref, "agent_proposal_stale", 64)
        expected_scope_ref = _scope_ref(
            expected_scope_ref, "agent_proposal_stale"
        )
        expected_proposal_hash = _expected_proposal_hash(
            expected_proposal_hash
        )
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {
                "command": "convert_agent_proposal_to_soft_constraint",
                "proposal_ref": proposal_ref,
                "expected_scope_ref": expected_scope_ref,
                "expected_proposal_hash": expected_proposal_hash,
                **({} if strength == 3 else {"strength": strength}),
            }
        )
        with self._database.write() as connection:
            replay = _collaboration_command(
                connection,
                idempotency_key,
                "proposal_to_constraint",
                command_hash,
            )
            if replay is None:
                row, guidance = _proposal_for_conversion(
                    connection,
                    proposal_ref=proposal_ref,
                    expected_scope_ref=expected_scope_ref,
                    expected_proposal_hash=expected_proposal_hash,
                )
                if materialized_work_materials is not None and guidance.get("work_materials") is not None:
                    guidance = {**guidance, "work_materials": materialized_work_materials}
                _confirmed_guidance(connection, expected_scope_ref, guidance, strength)
                if guidance.get("work_materials") is not None and material_committer is None:
                    raise OwnerConflict("guidance_material_confirmation_required")
                # Never freeze raw work_materials/work_material_refs into formal guidance_json;
                # materials are projected live from hc_work_material_references with visible_to_agents=1.
                formal_guidance = {
                    k: v
                    for k, v in guidance.items()
                    if k not in {"work_materials", "work_material_refs"}
                }
                constraint_ref = _create_formal_guidance(
                    connection, scope_ref=expected_scope_ref, guidance=formal_guidance,
                    strength=strength, source_proposal_ref=proposal_ref,
                    idempotency_key=idempotency_key,
                )
                _mark_proposal_converted(connection, row)
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "proposal_to_constraint",
                    command_hash,
                    constraint_ref,
                )
                connection.execute(
                    text(
                        "UPDATE human_collaboration_state SET revision = "
                        "revision + 1, soft_constraint_count = "
                        "soft_constraint_count + 1 WHERE singleton = 'owner'"
                    )
                )
                self._feed.record(
                    connection,
                    "human_collaboration.agent_proposal_converted",
                    {
                        "proposal_ref": proposal_ref,
                        "result_kind": "soft_constraint",
                        "result_ref": constraint_ref,
                    },
                )
            else:
                constraint_ref = replay
            if material_committer is not None:
                material_committer(connection, constraint_ref)
        proposal = self._query_agent_proposal(proposal_ref)
        constraint = self._query_soft_constraint(constraint_ref)
        if constraint.get("source_proposal_ref") != proposal_ref:
            raise OwnerConflict("agent_proposal_conversion_invalid")
        return {"proposal": proposal, "soft_constraint": constraint}

    def convert_agent_proposal_to_command_draft(
        self,
        proposal_ref: str,
        *,
        expected_scope_ref: str,
        expected_proposal_hash: str,
        idempotency_key: str,
    ) -> dict[str, object]:
        proposal_ref = _text(proposal_ref, "agent_proposal_stale", 64)
        expected_scope_ref = _scope_ref(
            expected_scope_ref, "agent_proposal_stale"
        )
        expected_proposal_hash = _expected_proposal_hash(
            expected_proposal_hash
        )
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {
                "command": "convert_agent_proposal_to_command_draft",
                "proposal_ref": proposal_ref,
                "expected_scope_ref": expected_scope_ref,
                "expected_proposal_hash": expected_proposal_hash,
            }
        )
        with self._database.write() as connection:
            replay = _collaboration_command(
                connection,
                idempotency_key,
                "proposal_to_command",
                command_hash,
            )
            if replay is None:
                row, proposal = _proposal_for_conversion(
                    connection,
                    proposal_ref=proposal_ref,
                    expected_scope_ref=expected_scope_ref,
                    expected_proposal_hash=expected_proposal_hash,
                )
                proposed_command = proposal.get("command", proposal)
                if not isinstance(proposed_command, dict):
                    raise OwnerConflict("command_draft_invalid")
                command = self._validate_command(proposed_command)
                intent_id = new_ref("intent")
                now = time.time()
                connection.execute(
                    text(
                        "INSERT INTO hc_command_intents (intent_id, scope_ref, "
                        "source_proposal_ref, current_revision, status, "
                        "created_at, updated_at) VALUES (:intent_id, :scope_ref, "
                        ":proposal_ref, 1, 'draft', :now, :now)"
                    ),
                    {
                        "intent_id": intent_id,
                        "scope_ref": expected_scope_ref,
                        "proposal_ref": proposal_ref,
                        "now": now,
                    },
                )
                self._insert_command_draft(connection, intent_id, 1, command, now)
                _mark_proposal_converted(connection, row)
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "proposal_to_command",
                    command_hash,
                    intent_id,
                )
                _advance_hc(
                    connection,
                    self._feed,
                    "human_collaboration.agent_proposal_converted",
                    {
                        "proposal_ref": proposal_ref,
                        "result_kind": "command_draft",
                        "result_ref": intent_id,
                    },
                )
            else:
                intent_id = replay
        proposal = self._query_agent_proposal(proposal_ref)
        command_draft = self.query_command(intent_id)
        if command_draft.get("source_proposal_ref") != proposal_ref:
            raise OwnerConflict("agent_proposal_conversion_invalid")
        return {"proposal": proposal, "command_draft": command_draft}

    def withdraw_soft_constraint(
        self,
        constraint_ref: str,
        expected_revision: int,
        idempotency_key: str,
    ) -> dict[str, object]:
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {
                "command": "withdraw_soft_constraint",
                "constraint_ref": constraint_ref,
                "expected_revision": expected_revision,
            }
        )
        with self._database.write() as connection:
            replay = _collaboration_command(
                connection, idempotency_key, "withdraw_constraint", command_hash
            )
            if replay is None:
                row = connection.execute(
                    text(
                        "SELECT * FROM hc_soft_constraints WHERE constraint_ref = "
                        ":constraint_ref"
                    ),
                    {"constraint_ref": constraint_ref},
                ).first()
                if row is None:
                    raise OwnerConflict("soft_constraint_not_found")
                if int(row.revision) != expected_revision or row.status != "active":
                    raise OwnerConflict("soft_constraint_stale")
                connection.execute(
                    text(
                        "UPDATE hc_soft_constraints SET status = 'withdrawn', "
                        "updated_at = :now WHERE constraint_ref = :constraint_ref"
                    ),
                    {"constraint_ref": constraint_ref, "now": time.time()},
                )
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "withdraw_constraint",
                    command_hash,
                    constraint_ref,
                )
                _advance_hc(
                    connection,
                    self._feed,
                    "human_collaboration.soft_constraint_withdrawn",
                    {"constraint_ref": constraint_ref},
                )
            else:
                constraint_ref = replay
        return self._query_soft_constraint(constraint_ref)

    def query_active_guidance_bindings(
        self, scope_ref: str
    ) -> list[dict[str, object]]:
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    "SELECT * FROM hc_soft_constraints WHERE scope_ref = :scope_ref "
                    "AND status = 'active' ORDER BY scope_ref, constraint_ref, "
                    "revision"
                ),
                {"scope_ref": scope_ref},
            ).all()
        return [guidance_binding_from_row(row) for row in rows]

    def verify_guidance_binding(self, binding: dict[str, object]) -> None:
        constraint_ref = binding.get("constraint_ref")
        if not isinstance(constraint_ref, str):
            raise OwnerConflict("guidance_binding_invalid")
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM hc_soft_constraints WHERE constraint_ref = "
                    ":constraint_ref AND status = 'active'"
                ),
                {"constraint_ref": constraint_ref},
            ).first()
        if row is None or binding != guidance_binding_from_row(row):
            raise OwnerConflict("guidance_binding_invalid")

    def _query_soft_constraint(self, constraint_ref: str) -> dict[str, object]:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM hc_soft_constraints WHERE constraint_ref = "
                    ":constraint_ref"
                ),
                {"constraint_ref": constraint_ref},
            ).first()
        if row is None:
            raise OwnerConflict("soft_constraint_not_found")
        guidance = decoded_object(row.guidance_json)
        if (
            canonical_hash(guidance) != row.guidance_hash
            or row.receipt_hash
            != _guidance_receipt_hash(
                row.constraint_ref,
                row.scope_ref,
                int(row.revision),
                row.guidance_hash,
            )
        ):
            raise OwnerConflict("soft_constraint_invalid")
        from meta_research.work_materials import material_submissions_for
        return {
            "constraint_ref": row.constraint_ref,
            "scope_ref": row.scope_ref,
            "source_proposal_ref": row.source_proposal_ref,
            "revision": int(row.revision),
            "guidance": guidance,
            "status": row.status,
            "issuer": HC_OWNER,
            "receipt_ref": row.receipt_ref,
            "receipt": AcceptanceReceipt(
                issuer=HC_OWNER,
                kind="soft_constraint",
                receipt_ref=row.receipt_ref,
                subject_ref=row.constraint_ref,
                payload_hash=row.receipt_hash,
            ).as_public_dict(),
            "created_at": float(row.created_at),
            "updated_at": float(row.updated_at),
            "work_materials": material_submissions_for(self._database, "guidance", constraint_ref),
        }

    def create_command_draft(
        self,
        scope_ref: str,
        command: dict[str, object],
        idempotency_key: str,
    ) -> dict[str, object]:
        scope_ref = _scope_ref(scope_ref, "command_scope_required")
        command = self._validate_command(command)
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {"command": "create_command_draft", "scope_ref": scope_ref, "draft": command}
        )
        with self._database.write() as connection:
            replay = _collaboration_command(
                connection, idempotency_key, "command_create", command_hash
            )
            if replay is None:
                intent_id = new_ref("intent")
                now = time.time()
                connection.execute(
                    text(
                        "INSERT INTO hc_command_intents (intent_id, scope_ref, "
                        "current_revision, status, created_at, updated_at) VALUES "
                        "(:intent_id, :scope_ref, 1, 'draft', :now, :now)"
                    ),
                    {"intent_id": intent_id, "scope_ref": scope_ref, "now": now},
                )
                self._insert_command_draft(connection, intent_id, 1, command, now)
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "command_create",
                    command_hash,
                    intent_id,
                )
                _advance_hc(
                    connection,
                    self._feed,
                    "human_collaboration.command_draft_created",
                    {"intent_id": intent_id, "scope_ref": scope_ref},
                )
            else:
                intent_id = replay
        return self.query_command(intent_id)

    def revise_command_draft(
        self,
        intent_id: str,
        expected_revision: int,
        command: dict[str, object],
        idempotency_key: str,
    ) -> dict[str, object]:
        command = self._validate_command(command)
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {
                "command": "revise_command_draft",
                "intent_id": intent_id,
                "expected_revision": expected_revision,
                "draft": command,
            }
        )
        with self._database.write() as connection:
            replay = _collaboration_command(
                connection, idempotency_key, "command_revise", command_hash
            )
            if replay is None:
                intent = connection.execute(
                    text(
                        "SELECT * FROM hc_command_intents WHERE intent_id = :intent_id"
                    ),
                    {"intent_id": intent_id},
                ).first()
                if intent is None:
                    raise OwnerConflict("command_intent_not_found")
                if (
                    int(intent.current_revision) != expected_revision
                    or intent.status in {"confirmed", "cancelled"}
                ):
                    raise OwnerConflict("command_draft_stale")
                revision = expected_revision + 1
                now = time.time()
                self._insert_command_draft(connection, intent_id, revision, command, now)
                connection.execute(
                    text(
                        "UPDATE hc_command_intents SET current_revision = :revision, "
                        "status = 'draft', updated_at = :now WHERE intent_id = :intent_id"
                    ),
                    {"revision": revision, "now": now, "intent_id": intent_id},
                )
                connection.execute(
                    text(
                        "UPDATE hc_command_previews SET status = 'stale' WHERE "
                        "intent_id = :intent_id AND status = 'current'"
                    ),
                    {"intent_id": intent_id},
                )
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "command_revise",
                    command_hash,
                    intent_id,
                )
                _advance_hc(
                    connection,
                    self._feed,
                    "human_collaboration.command_draft_revised",
                    {"intent_id": intent_id, "draft_revision": revision},
                )
        return self.query_command(intent_id)

    def _insert_command_draft(
        self, connection, intent_id: str, revision: int, command: dict[str, object], now: float
    ) -> None:
        connection.execute(
            text(
                "INSERT INTO hc_command_drafts (intent_id, draft_revision, draft_json, "
                "draft_hash, created_at) VALUES (:intent_id, :revision, :draft_json, "
                ":draft_hash, :now)"
            ),
            {
                "intent_id": intent_id,
                "revision": revision,
                "draft_json": canonical_json(command),
                "draft_hash": canonical_hash(command),
                "now": now,
            },
        )

    def preview_command(
        self,
        intent_id: str,
        draft_revision: int,
        draft_hash: str,
        idempotency_key: str,
    ) -> dict[str, object]:
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {
                "command": "preview_command",
                "intent_id": intent_id,
                "draft_revision": draft_revision,
                "draft_hash": draft_hash,
            }
        )
        intent, draft_row, draft = self._current_command(
            intent_id, draft_revision, draft_hash
        )
        payload = cast(dict[str, object], draft["payload"])
        if draft["command_kind"] == "research_control":
            if self._control_preview_resolver is None:
                raise OwnerConflict("research_control_unavailable")
            owner_previews, owner_revisions = self._control_preview_resolver(
                str(intent.scope_ref), payload
            )
            if (
                not owner_previews
                or set(owner_revisions)
                != {str(item.get("source_owner")) for item in owner_previews}
                or any(
                    item.get("digest")
                    != canonical_hash(
                        {key: value for key, value in item.items() if key != "digest"}
                    )
                    for item in owner_previews
                )
            ):
                raise OwnerConflict("command_owner_preview_invalid")
        else:
            with self._database.read() as connection:
                authorization_count = int(
                    connection.execute(
                        text(
                            "SELECT authorization_count FROM human_collaboration_state "
                            "WHERE singleton = 'owner'"
                        )
                    ).scalar_one()
                )
            capability = cast(str, payload["capability"])
            decision = cast(str, payload["decision"])
            scope = cast(dict[str, object], payload["scope"])
            target_assertion = {
                "owner": HC_OWNER,
                "operation": "decide_capability_authorization",
                "intent_id": intent_id,
                "capability": capability,
                "decision": decision,
                "scope_hash": canonical_hash(scope),
                "authorization_head": authorization_count,
            }
            owner_preview = {
                "source_owner": HC_OWNER,
                "target_assertion": target_assertion,
                "will_happen": [
                    f"record an independent {decision} decision for {capability}"
                ],
                "will_not_happen": [
                    "confirmation alone will not grant the capability",
                    "no domain effect, Owner acceptance, Run, or Stage transition occurs",
                    "the authorization cannot exceed the system hard ceiling",
                ],
                "risks": [
                    "a grant may permit the exact high-risk capability inside its narrow scope"
                ],
                "stale_conditions": [
                    "the command draft changes",
                    "the capability authorization head changes",
                ],
            }
            owner_previews = [
                {**owner_preview, "digest": canonical_hash(owner_preview)}
            ]
            owner_revisions = {"human_collaboration": authorization_count}
        with self._database.write() as connection:
            replay = _collaboration_command(
                connection, idempotency_key, "command_preview", command_hash
            )
            if replay is None:
                # Re-check after deterministic computation; no stale preview is persisted.
                current = connection.execute(
                    text(
                        "SELECT * FROM hc_command_intents WHERE intent_id = :intent_id"
                    ),
                    {"intent_id": intent_id},
                ).first()
                if current is None or int(current.current_revision) != draft_revision:
                    raise OwnerConflict("command_draft_stale")
                preview_ref = new_ref("impact_preview")
                preview_payload = {
                    "intent_id": intent_id,
                    "draft_revision": draft_revision,
                    "draft_hash": draft_hash,
                    "owner_previews": owner_previews,
                    "owner_revisions": owner_revisions,
                }
                preview_hash = canonical_hash(preview_payload)
                now = time.time()
                connection.execute(
                    text(
                        "UPDATE hc_command_previews SET status = 'stale' WHERE "
                        "intent_id = :intent_id AND status = 'current'"
                    ),
                    {"intent_id": intent_id},
                )
                connection.execute(
                    text(
                        "INSERT INTO hc_command_previews (preview_ref, intent_id, "
                        "draft_revision, draft_hash, owner_previews_json, "
                        "owner_previews_hash, owner_revisions_json, "
                        "owner_revisions_hash, preview_hash, status, created_at) VALUES "
                        "(:preview_ref, :intent_id, :draft_revision, :draft_hash, "
                        ":owner_previews_json, :owner_previews_hash, "
                        ":owner_revisions_json, :owner_revisions_hash, :preview_hash, "
                        "'current', :now)"
                    ),
                    {
                        "preview_ref": preview_ref,
                        "intent_id": intent_id,
                        "draft_revision": draft_revision,
                        "draft_hash": draft_hash,
                        "owner_previews_json": canonical_json(owner_previews),
                        "owner_previews_hash": canonical_hash(owner_previews),
                        "owner_revisions_json": canonical_json(owner_revisions),
                        "owner_revisions_hash": canonical_hash(owner_revisions),
                        "preview_hash": preview_hash,
                        "now": now,
                    },
                )
                connection.execute(
                    text(
                        "UPDATE hc_command_intents SET status = 'previewed', "
                        "updated_at = :now WHERE intent_id = :intent_id"
                    ),
                    {"intent_id": intent_id, "now": now},
                )
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "command_preview",
                    command_hash,
                    preview_ref,
                )
                _advance_hc(
                    connection,
                    self._feed,
                    "human_collaboration.command_preview_recorded",
                    {"intent_id": intent_id, "preview_ref": preview_ref},
                )
            else:
                preview_ref = replay
        return self.query_command(intent_id)

    def confirm_command(
        self,
        intent_id: str,
        draft_revision: int,
        draft_hash: str,
        preview_ref: str,
        preview_hash: str,
        idempotency_key: str,
    ) -> dict[str, object]:
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {
                "command": "confirm_command",
                "intent_id": intent_id,
                "draft_revision": draft_revision,
                "draft_hash": draft_hash,
                "preview_ref": preview_ref,
                "preview_hash": preview_hash,
            }
        )
        with self._database.read() as connection:
            replay = _collaboration_command(
                connection, idempotency_key, "command_confirm", command_hash
            )
        if replay is not None:
            return self.query_command(intent_id)
        try:
            _intent, _draft_row, confirmed_draft = self._current_command(
                intent_id, draft_revision, draft_hash
            )
        except OwnerConflict as error:
            if error.code == "command_draft_stale":
                raise OwnerConflict("command_preview_stale") from error
            raise
        with self._database.write() as connection:
            replay = _collaboration_command(
                connection, idempotency_key, "command_confirm", command_hash
            )
            if replay is None:
                preview = connection.execute(
                    text(
                        "SELECT * FROM hc_command_previews WHERE preview_ref = "
                        ":preview_ref AND intent_id = :intent_id"
                    ),
                    {"preview_ref": preview_ref, "intent_id": intent_id},
                ).first()
                if (
                    preview is None
                    or preview.status != "current"
                    or int(preview.draft_revision) != draft_revision
                    or preview.draft_hash != draft_hash
                    or preview.preview_hash != preview_hash
                ):
                    raise OwnerConflict("command_preview_stale")
                owner_revisions = decoded_object(preview.owner_revisions_json)
                if canonical_hash(owner_revisions) != preview.owner_revisions_hash:
                    raise OwnerConflict("command_preview_stale")
                expected_owner_revisions = _current_owner_revisions(
                    connection, tuple(owner_revisions)
                )
                if owner_revisions != expected_owner_revisions:
                    raise OwnerConflict("command_preview_stale")
                confirmation_ref = new_ref("human_confirmation")
                receipt_hash = canonical_hash(
                    {
                        "schema_ref": COMMAND_CONFIRMATION_SCHEMA,
                        "issuer": HC_OWNER,
                        "intent_id": intent_id,
                        "draft_revision": draft_revision,
                        "draft_hash": draft_hash,
                        "preview_ref": preview_ref,
                        "preview_hash": preview_hash,
                    }
                )
                now = time.time()
                connection.execute(
                    text(
                        "INSERT INTO hc_command_confirmations (confirmation_ref, "
                        "intent_id, draft_revision, draft_hash, preview_ref, "
                        "preview_hash, receipt_hash, created_at) VALUES "
                        "(:confirmation_ref, :intent_id, :draft_revision, "
                        ":draft_hash, :preview_ref, :preview_hash, :receipt_hash, :now)"
                    ),
                    {
                        "confirmation_ref": confirmation_ref,
                        "intent_id": intent_id,
                        "draft_revision": draft_revision,
                        "draft_hash": draft_hash,
                        "preview_ref": preview_ref,
                        "preview_hash": preview_hash,
                        "receipt_hash": receipt_hash,
                        "now": now,
                    },
                )
                connection.execute(
                    text(
                        "UPDATE hc_command_previews SET status = 'consumed' WHERE "
                        "preview_ref = :preview_ref"
                    ),
                    {"preview_ref": preview_ref},
                )
                connection.execute(
                    text(
                        "UPDATE hc_command_intents SET status = 'confirmed', "
                        "updated_at = :now WHERE intent_id = :intent_id"
                    ),
                    {"intent_id": intent_id, "now": now},
                )
                _record_collaboration_command(
                    connection,
                    idempotency_key,
                    "command_confirm",
                    command_hash,
                    confirmation_ref,
                )
                _advance_hc(
                    connection,
                    self._feed,
                    "human_collaboration.command_confirmed",
                    {"intent_id": intent_id, "confirmation_ref": confirmation_ref},
                )
        return self.query_command(intent_id)

    def invalidate_command_preview(
        self,
        intent_id: str,
        draft_revision: int,
        draft_hash: str,
        preview_ref: str,
        preview_hash: str,
    ) -> dict[str, object]:
        """Persist that an exact external binding can no longer be confirmed."""

        _scope_ref(intent_id, "command_preview_invalid")
        _scope_ref(preview_ref, "command_preview_invalid")
        if (
            type(draft_revision) is not int
            or draft_revision < 1
            or re.fullmatch(r"[0-9a-f]{64}", draft_hash) is None
            or re.fullmatch(r"[0-9a-f]{64}", preview_hash) is None
        ):
            raise OwnerConflict("command_preview_invalid")
        with self._database.write() as connection:
            preview = connection.execute(
                text(
                    "SELECT status FROM hc_command_previews WHERE preview_ref = "
                    ":preview_ref AND intent_id = :intent_id AND draft_revision = "
                    ":draft_revision AND draft_hash = :draft_hash AND preview_hash = "
                    ":preview_hash"
                ),
                {
                    "preview_ref": preview_ref,
                    "intent_id": intent_id,
                    "draft_revision": draft_revision,
                    "draft_hash": draft_hash,
                    "preview_hash": preview_hash,
                },
            ).first()
            if preview is not None and preview.status == "current":
                now = time.time()
                connection.execute(
                    text(
                        "UPDATE hc_command_previews SET status = 'stale' WHERE "
                        "preview_ref = :preview_ref AND status = 'current'"
                    ),
                    {"preview_ref": preview_ref},
                )
                connection.execute(
                    text(
                        "UPDATE hc_command_intents SET status = 'draft', updated_at = "
                        ":now WHERE intent_id = :intent_id AND status = 'previewed'"
                    ),
                    {"intent_id": intent_id, "now": now},
                )
                _advance_hc(
                    connection,
                    self._feed,
                    "human_collaboration.command_preview_stale",
                    {"intent_id": intent_id, "preview_ref": preview_ref},
                )
        return self.query_command(intent_id)

    def _current_command(
        self, intent_id: str, revision: int, draft_hash: str
    ):
        with self._database.read() as connection:
            intent = connection.execute(
                text("SELECT * FROM hc_command_intents WHERE intent_id = :intent_id"),
                {"intent_id": intent_id},
            ).first()
            draft = connection.execute(
                text(
                    "SELECT * FROM hc_command_drafts WHERE intent_id = :intent_id "
                    "AND draft_revision = :revision"
                ),
                {"intent_id": intent_id, "revision": revision},
            ).first()
        if (
            intent is None
            or draft is None
            or int(intent.current_revision) != revision
            or draft.draft_hash != draft_hash
        ):
            raise OwnerConflict("command_draft_stale")
        document = decoded_object(draft.draft_json)
        if canonical_hash(document) != draft.draft_hash:
            raise OwnerConflict("command_draft_invalid")
        return intent, draft, document

    def query_command(self, intent_id: str) -> dict[str, object]:
        with self._database.read() as connection:
            intent = connection.execute(
                text("SELECT * FROM hc_command_intents WHERE intent_id = :intent_id"),
                {"intent_id": intent_id},
            ).first()
            if intent is None:
                raise OwnerConflict("command_intent_not_found")
            draft = connection.execute(
                text(
                    "SELECT * FROM hc_command_drafts WHERE intent_id = :intent_id "
                    "AND draft_revision = :revision"
                ),
                {"intent_id": intent_id, "revision": intent.current_revision},
            ).first()
            preview = connection.execute(
                text(
                    "SELECT * FROM hc_command_previews WHERE intent_id = :intent_id "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"intent_id": intent_id},
            ).first()
            confirmation = connection.execute(
                text(
                    "SELECT * FROM hc_command_confirmations WHERE intent_id = :intent_id"
                ),
                {"intent_id": intent_id},
            ).first()
            authorization_ref = (
                None
                if confirmation is None
                else connection.execute(
                    text(
                        "SELECT authorization_ref FROM "
                        "hc_capability_authorizations WHERE "
                        "basis_confirmation_ref = :confirmation_ref AND "
                        "is_current = 1 ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"confirmation_ref": confirmation.confirmation_ref},
                ).scalar_one_or_none()
            )
            execution = connection.execute(
                text(
                    "SELECT * FROM hc_command_executions WHERE intent_id = "
                    ":intent_id"
                ),
                {"intent_id": intent_id},
            ).first()
        document = decoded_object(draft.draft_json)
        if canonical_hash(document) != draft.draft_hash:
            raise OwnerConflict("command_draft_invalid")
        result: dict[str, object] = {
            "intent_id": intent.intent_id,
            "scope_ref": intent.scope_ref,
            "source_proposal_ref": intent.source_proposal_ref,
            "status": intent.status,
            "draft_revision": int(draft.draft_revision),
            "draft_hash": draft.draft_hash,
            "draft": document,
            "executed": execution is not None,
            "impact_preview": None,
            "confirmation_receipt": None,
        }
        if preview is not None:
            owner_previews = json.loads(preview.owner_previews_json)
            owner_revisions = decoded_object(preview.owner_revisions_json)
            if (
                canonical_hash(owner_previews) != preview.owner_previews_hash
                or canonical_hash(owner_revisions) != preview.owner_revisions_hash
                or canonical_hash(
                    {
                        "intent_id": intent_id,
                        "draft_revision": int(preview.draft_revision),
                        "draft_hash": preview.draft_hash,
                        "owner_previews": owner_previews,
                        "owner_revisions": owner_revisions,
                    }
                )
                != preview.preview_hash
            ):
                raise OwnerConflict("command_preview_invalid")
            result["impact_preview"] = {
                "preview_ref": preview.preview_ref,
                "preview_hash": preview.preview_hash,
                "draft_revision": int(preview.draft_revision),
                "draft_hash": preview.draft_hash,
                "owner_previews": owner_previews,
                "owner_revisions": owner_revisions,
                "status": preview.status,
            }
        if confirmation is not None:
            expected_hash = canonical_hash(
                {
                    "schema_ref": COMMAND_CONFIRMATION_SCHEMA,
                    "issuer": HC_OWNER,
                    "intent_id": intent_id,
                    "draft_revision": int(confirmation.draft_revision),
                    "draft_hash": confirmation.draft_hash,
                    "preview_ref": confirmation.preview_ref,
                    "preview_hash": confirmation.preview_hash,
                }
            )
            if expected_hash != confirmation.receipt_hash:
                raise OwnerConflict("command_confirmation_invalid")
            result["confirmation_receipt"] = {
                **AcceptanceReceipt(
                    issuer=HC_OWNER,
                    kind="human_confirmation",
                    receipt_ref=confirmation.confirmation_ref,
                    subject_ref=intent_id,
                    payload_hash=confirmation.receipt_hash,
                ).as_public_dict(),
                "status": "accepted",
            }
        if authorization_ref is not None:
            result["authorization"] = self.query_authorization(
                str(authorization_ref)
            )
        if execution is not None:
            owner_receipts = json.loads(execution.owner_receipts_json)
            expected_execution_receipt_hash = canonical_hash(
                {
                    "issuer": HC_OWNER,
                    "kind": "confirmed_command_execution",
                    "subject_ref": execution.execution_ref,
                    "intent_id": execution.intent_id,
                    "confirmation_receipt_ref": execution.confirmation_ref,
                    "command_hash": execution.command_hash,
                    "owner_receipts_hash": execution.owner_receipts_hash,
                }
            )
            if (
                canonical_json(owner_receipts) != execution.owner_receipts_json
                or canonical_hash(owner_receipts) != execution.owner_receipts_hash
                or execution.receipt_hash != expected_execution_receipt_hash
            ):
                raise OwnerConflict("command_execution_receipt_invalid")
            result["control_execution"] = {
                "execution_ref": execution.execution_ref,
                "status": execution.status,
                "owner_receipts": owner_receipts,
                "receipt_ref": execution.receipt_ref,
                "receipt_hash": execution.receipt_hash,
            }
        return result

    def query_command_by_idempotency_key(
        self, idempotency_key: str, *, command_kind: str
    ) -> dict[str, object] | None:
        _idempotency_key(idempotency_key)
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT command_kind, result_ref FROM hc_collaboration_commands "
                    "WHERE idempotency_key = :idempotency_key"
                ),
                {"idempotency_key": idempotency_key},
            ).first()
        if row is None:
            return None
        if row.command_kind != command_kind:
            raise OwnerConflict("idempotency_conflict")
        return self.query_command(str(row.result_ref))

    def _validate_command(self, value: dict[str, object]) -> dict[str, object]:
        command = _document(value, "command_draft_invalid")
        if set(command) != {"command_kind", "payload"}:
            raise OwnerConflict("command_draft_invalid")
        if command["command_kind"] not in _HARD_COMMAND_KINDS:
            raise OwnerConflict("command_kind_not_confirmation_gated")
        if command["command_kind"] == "research_control":
            command["payload"] = validate_control_payload(command["payload"])
            _reject_secret_content(command)
            return command
        payload = command["payload"]
        if not isinstance(payload, dict):
            raise OwnerConflict("command_payload_invalid")
        if command["command_kind"] == "capability_authorization":
            if set(payload) != {"capability", "decision", "scope"}:
                raise OwnerConflict("command_payload_invalid")
            _text(payload["capability"], "capability_required", 64)
            if payload["decision"] not in {"granted", "denied", "revoked"}:
                raise OwnerConflict("authorization_decision_invalid")
            _document(payload["scope"], "authorization_scope_invalid")
        else:
            raise OwnerConflict("command_target_unavailable")
        _reject_secret_content(command)
        return command

    def decide_capability_authorization(
        self,
        scope_ref: str,
        decision: dict[str, object],
        idempotency_key: str,
    ) -> dict[str, object]:
        scope_ref = _scope_ref(scope_ref, "authorization_scope_required")
        decision = _document(decision, "authorization_decision_invalid")
        if set(decision) != {
            "capability",
            "decision",
            "scope",
            "confirmation_receipt_ref",
        }:
            raise OwnerConflict("authorization_decision_invalid")
        capability = _text(decision["capability"], "capability_required", 64)
        outcome = decision["decision"]
        if outcome not in {"granted", "denied", "revoked"}:
            raise OwnerConflict("authorization_decision_invalid")
        scope = _document(decision["scope"], "authorization_scope_invalid")
        confirmation_ref = _text(
            decision["confirmation_receipt_ref"],
            "authorization_confirmation_required",
            64,
        )
        with self._database.read() as connection:
            confirmation = connection.execute(
                text(
                    "SELECT confirmations.*, drafts.draft_json, drafts.draft_hash "
                    "AS stored_draft_hash, intents.scope_ref AS intent_scope_ref "
                    ", previews.owner_previews_json, "
                    "previews.owner_previews_hash, previews.owner_revisions_json, "
                    "previews.owner_revisions_hash, previews.preview_hash AS "
                    "stored_preview_hash "
                    "FROM hc_command_confirmations AS "
                    "confirmations JOIN hc_command_drafts AS drafts ON "
                    "drafts.intent_id = confirmations.intent_id AND "
                    "drafts.draft_revision = confirmations.draft_revision JOIN "
                    "hc_command_intents AS intents ON intents.intent_id = "
                    "confirmations.intent_id JOIN hc_command_previews AS previews "
                    "ON previews.preview_ref = confirmations.preview_ref WHERE "
                    "confirmations.confirmation_ref = :confirmation_ref"
                ),
                {"confirmation_ref": confirmation_ref},
            ).first()
        if confirmation is None:
            raise OwnerConflict("authorization_confirmation_invalid")
        confirmed_draft = decoded_object(confirmation.draft_json)
        try:
            owner_previews = json.loads(confirmation.owner_previews_json)
            owner_revisions = decoded_object(confirmation.owner_revisions_json)
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise OwnerConflict("authorization_confirmation_invalid") from error
        matching_previews = [
            preview
            for preview in owner_previews
            if isinstance(preview, dict)
            and preview.get("source_owner") == HC_OWNER
            and isinstance(preview.get("target_assertion"), dict)
        ] if isinstance(owner_previews, list) else []
        target_assertion = (
            matching_previews[0].get("target_assertion")
            if len(matching_previews) == 1
            else None
        )
        expected_authorization_head = (
            target_assertion.get("authorization_head")
            if isinstance(target_assertion, dict)
            else None
        )
        expected_preview_hash = canonical_hash(
            {
                "intent_id": confirmation.intent_id,
                "draft_revision": int(confirmation.draft_revision),
                "draft_hash": confirmation.draft_hash,
                "owner_previews": owner_previews,
                "owner_revisions": owner_revisions,
            }
        )
        expected_confirmation_hash = canonical_hash(
            {
                "schema_ref": COMMAND_CONFIRMATION_SCHEMA,
                "issuer": HC_OWNER,
                "intent_id": confirmation.intent_id,
                "draft_revision": int(confirmation.draft_revision),
                "draft_hash": confirmation.draft_hash,
                "preview_ref": confirmation.preview_ref,
                "preview_hash": confirmation.preview_hash,
            }
        )
        if (
            canonical_hash(confirmed_draft) != confirmation.stored_draft_hash
            or confirmation.draft_hash != confirmation.stored_draft_hash
            or confirmation.intent_scope_ref != scope_ref
            or canonical_hash(owner_previews) != confirmation.owner_previews_hash
            or canonical_hash(owner_revisions) != confirmation.owner_revisions_hash
            or confirmation.preview_hash != confirmation.stored_preview_hash
            or confirmation.preview_hash != expected_preview_hash
            or confirmation.receipt_hash != expected_confirmation_hash
            or len(matching_previews) != 1
            or matching_previews[0].get("digest")
            != canonical_hash(
                {
                    key: value
                    for key, value in matching_previews[0].items()
                    if key != "digest"
                }
            )
            or confirmed_draft.get("command_kind") != "capability_authorization"
            or confirmed_draft.get("payload")
            != {
                "capability": capability,
                "decision": outcome,
                "scope": scope,
            }
            or not isinstance(expected_authorization_head, int)
            or isinstance(expected_authorization_head, bool)
            or owner_revisions
            != {"human_collaboration": expected_authorization_head}
            or target_assertion
            != {
                "owner": HC_OWNER,
                "operation": "decide_capability_authorization",
                "intent_id": confirmation.intent_id,
                "capability": capability,
                "decision": outcome,
                "scope_hash": canonical_hash(scope),
                "authorization_head": expected_authorization_head,
            }
        ):
            raise OwnerConflict("authorization_confirmation_invalid")
        requirement = {"capability": capability, "scope": scope}
        policy = {
            "schema_ref": "meta-research/narrow-capability-policy/v1",
            "capability": capability,
            "scope": scope,
            "decision": outcome,
        }
        return self._record_authorization(
            scope_ref=scope_ref,
            authorization_kind="capability",
            capability=capability,
            decision=cast(str, outcome),
            requirement=requirement,
            policy=policy,
            target_assertion=cast(dict[str, object], target_assertion),
            initialization_id=None,
            basis_preview_ref=confirmation.preview_ref,
            basis_preview_hash=confirmation.preview_hash,
            basis_confirmation_ref=confirmation_ref,
            basis_confirmation_hash=confirmation.receipt_hash,
            quest_ref=None,
            quest_receipt_ref=None,
            quest_receipt_hash=None,
            expected_authorization_head=expected_authorization_head,
            idempotency_key=idempotency_key,
        )

    def ensure_broad_research_authorization(
        self,
        *,
        quest_ref: str,
        initialization_id: str,
        target_assertion: dict[str, object],
        preview_ref: str,
        preview_hash: str,
        confirmation_receipt_ref: str,
        confirmation_receipt_hash: str,
        quest_receipt: AcceptanceReceipt,
    ) -> dict[str, object]:
        target_assertion = _document(
            target_assertion, "broad_research_authorization_basis_invalid"
        )
        unsigned_assertion = {
            key: value for key, value in target_assertion.items() if key != "target_hash"
        }
        bindings = target_assertion.get("bindings")
        if (
            target_assertion.get("owner") != HC_OWNER
            or target_assertion.get("operation")
            != "issue_broad_research_authorization"
            or target_assertion.get("target_hash")
            != canonical_hash(unsigned_assertion)
            or not isinstance(bindings, dict)
            or bindings.get("initialization_id") != initialization_id
        ):
            raise OwnerConflict("broad_research_authorization_basis_invalid")
        policy = bindings.get("policy")
        if (
            not isinstance(policy, dict)
            or bindings.get("policy_hash") != canonical_hash(policy)
            or policy.get("schema_ref")
            not in {
                BROAD_RESEARCH_POLICY["schema_ref"],
                LEGACY_BROAD_RESEARCH_POLICY["schema_ref"],
            }
        ):
            raise OwnerConflict("broad_research_authorization_basis_invalid")
        requirement = {
            "quest_ref": quest_ref,
            "initialization_id": initialization_id,
            "target_assertion_hash": target_assertion["target_hash"],
            "policy_hash": bindings["policy_hash"],
            "resource_envelope_ref": bindings.get("resource_envelope_ref"),
            "resource_envelope_hash": bindings.get("resource_envelope_hash"),
            "resource_hard_ceiling": bindings.get("hard_ceiling"),
        }
        return self._record_authorization(
            scope_ref=f"quest:{quest_ref}",
            authorization_kind="broad_research",
            capability=None,
            decision="granted",
            requirement=requirement,
            policy=cast(dict[str, object], policy),
            target_assertion=target_assertion,
            initialization_id=initialization_id,
            basis_preview_ref=preview_ref,
            basis_preview_hash=preview_hash,
            basis_confirmation_ref=confirmation_receipt_ref,
            basis_confirmation_hash=confirmation_receipt_hash,
            quest_ref=quest_ref,
            quest_receipt_ref=quest_receipt.receipt_ref,
            quest_receipt_hash=quest_receipt.payload_hash,
            expected_authorization_head=None,
            idempotency_key=f"broad-research:{quest_ref}",
        )

    def _record_authorization(
        self,
        *,
        scope_ref: str,
        authorization_kind: str,
        capability: str | None,
        decision: str,
        requirement: dict[str, object],
        policy: dict[str, object],
        target_assertion: dict[str, object],
        initialization_id: str | None,
        basis_preview_ref: str | None,
        basis_preview_hash: str | None,
        basis_confirmation_ref: str,
        basis_confirmation_hash: str,
        quest_ref: str | None,
        quest_receipt_ref: str | None,
        quest_receipt_hash: str | None,
        expected_authorization_head: int | None,
        idempotency_key: str,
    ) -> dict[str, object]:
        _idempotency_key(idempotency_key)
        command_hash = canonical_hash(
            {
                "command": "record_authorization",
                "scope_ref": scope_ref,
                "authorization_kind": authorization_kind,
                "capability": capability,
                "decision": decision,
                "requirement": requirement,
                "policy": policy,
                "target_assertion": target_assertion,
                "initialization_id": initialization_id,
                "basis_preview_ref": basis_preview_ref,
                "basis_preview_hash": basis_preview_hash,
                "basis_confirmation_ref": basis_confirmation_ref,
                "basis_confirmation_hash": basis_confirmation_hash,
                "quest_ref": quest_ref,
                "quest_receipt_ref": quest_receipt_ref,
                "quest_receipt_hash": quest_receipt_hash,
            }
        )
        target_assertion_hash = canonical_hash(target_assertion)
        requirement_hash = canonical_hash(requirement)
        policy_hash = canonical_hash(policy)
        policy_schema_ref = policy.get("schema_ref")
        if not isinstance(policy_schema_ref, str) or not policy_schema_ref:
            raise OwnerConflict("capability_authorization_policy_invalid")
        with self._database.write() as connection:
            existing = connection.execute(
                text(
                    "SELECT * FROM hc_capability_authorizations WHERE "
                    "idempotency_key = :idempotency_key"
                ),
                {"idempotency_key": idempotency_key},
            ).first()
            if existing is not None:
                if existing.receipt_hash != _authorization_receipt_hash(
                    authorization_ref=existing.authorization_ref,
                    scope_ref=scope_ref,
                    authorization_kind=authorization_kind,
                    revision=int(existing.revision),
                    initialization_id=initialization_id,
                    capability=capability,
                    decision=decision,
                    target_assertion_hash=target_assertion_hash,
                    requirement_hash=requirement_hash,
                    policy_schema_ref=policy_schema_ref,
                    policy_hash=policy_hash,
                    basis_preview_ref=basis_preview_ref,
                    basis_preview_hash=basis_preview_hash,
                    basis_confirmation_ref=basis_confirmation_ref,
                    basis_confirmation_hash=basis_confirmation_hash,
                    quest_ref=quest_ref,
                    quest_receipt_ref=quest_receipt_ref,
                    quest_receipt_hash=quest_receipt_hash,
                ):
                    raise OwnerConflict("idempotency_conflict")
                authorization_ref = existing.authorization_ref
            else:
                if expected_authorization_head is not None:
                    current_authorization_head = int(
                        connection.execute(
                            text(
                                "SELECT authorization_count FROM "
                                "human_collaboration_state WHERE singleton = 'owner'"
                            )
                        ).scalar_one()
                    )
                    if current_authorization_head != expected_authorization_head:
                        raise OwnerConflict("authorization_confirmation_stale")
                if authorization_kind == "capability":
                    latest_revision = connection.execute(
                        text(
                            "SELECT COALESCE(MAX(revision), 0) FROM "
                            "hc_capability_authorizations WHERE authorization_kind = "
                            "'capability' AND scope_ref = :scope_ref AND capability = "
                            ":capability"
                        ),
                        {"scope_ref": scope_ref, "capability": capability},
                    ).scalar_one()
                else:
                    latest_revision = connection.execute(
                        text(
                            "SELECT COALESCE(MAX(revision), 0) FROM "
                            "hc_capability_authorizations WHERE authorization_kind = "
                            "'broad_research' AND quest_ref = :quest_ref"
                        ),
                        {"quest_ref": quest_ref},
                    ).scalar_one()
                revision = int(latest_revision) + 1
                authorization_ref = new_ref("authorization")
                receipt_ref = new_ref("hc_receipt")
                receipt_hash = _authorization_receipt_hash(
                    authorization_ref=authorization_ref,
                    scope_ref=scope_ref,
                    authorization_kind=authorization_kind,
                    revision=revision,
                    initialization_id=initialization_id,
                    capability=capability,
                    decision=decision,
                    target_assertion_hash=target_assertion_hash,
                    requirement_hash=requirement_hash,
                    policy_schema_ref=policy_schema_ref,
                    policy_hash=policy_hash,
                    basis_preview_ref=basis_preview_ref,
                    basis_preview_hash=basis_preview_hash,
                    basis_confirmation_ref=basis_confirmation_ref,
                    basis_confirmation_hash=basis_confirmation_hash,
                    quest_ref=quest_ref,
                    quest_receipt_ref=quest_receipt_ref,
                    quest_receipt_hash=quest_receipt_hash,
                )
                now = time.time()
                if authorization_kind == "capability":
                    connection.execute(
                        text(
                            "UPDATE hc_capability_authorizations SET is_current = 0 "
                            "WHERE authorization_kind = 'capability' AND scope_ref = "
                            ":scope_ref AND capability = :capability AND is_current = 1"
                        ),
                        {"scope_ref": scope_ref, "capability": capability},
                    )
                connection.execute(
                    text(
                        "INSERT INTO hc_capability_authorizations "
                        "(authorization_ref, scope_ref, authorization_kind, revision, "
                        "initialization_id, capability, decision, status, "
                        "target_assertion_json, target_assertion_hash, "
                        "requirement_json, requirement_hash, policy_schema_ref, "
                        "policy_json, policy_hash, basis_preview_ref, "
                        "basis_preview_hash, basis_confirmation_ref, "
                        "basis_confirmation_hash, quest_ref, quest_receipt_ref, "
                        "quest_receipt_hash, is_current, receipt_ref, receipt_hash, "
                        "idempotency_key, created_at) VALUES (:authorization_ref, "
                        ":scope_ref, :authorization_kind, :revision, "
                        ":initialization_id, "
                        ":capability, :decision, :status, :target_assertion_json, "
                        ":target_assertion_hash, :requirement_json, "
                        ":requirement_hash, :policy_schema_ref, :policy_json, "
                        ":policy_hash, :basis_preview_ref, :basis_preview_hash, "
                        ":basis_confirmation_ref, :basis_confirmation_hash, "
                        ":quest_ref, :quest_receipt_ref, :quest_receipt_hash, 1, "
                        ":receipt_ref, :receipt_hash, :idempotency_key, :now)"
                    ),
                    {
                        "authorization_ref": authorization_ref,
                        "scope_ref": scope_ref,
                        "authorization_kind": authorization_kind,
                        "revision": revision,
                        "initialization_id": initialization_id,
                        "capability": capability,
                        "decision": decision,
                        "status": decision,
                        "target_assertion_json": canonical_json(target_assertion),
                        "target_assertion_hash": target_assertion_hash,
                        "requirement_json": canonical_json(requirement),
                        "requirement_hash": requirement_hash,
                        "policy_schema_ref": policy_schema_ref,
                        "policy_json": canonical_json(policy),
                        "policy_hash": policy_hash,
                        "basis_preview_ref": basis_preview_ref,
                        "basis_preview_hash": basis_preview_hash,
                        "basis_confirmation_ref": basis_confirmation_ref,
                        "basis_confirmation_hash": basis_confirmation_hash,
                        "quest_ref": quest_ref,
                        "quest_receipt_ref": quest_receipt_ref,
                        "quest_receipt_hash": quest_receipt_hash,
                        "receipt_ref": receipt_ref,
                        "receipt_hash": receipt_hash,
                        "idempotency_key": idempotency_key,
                        "now": now,
                    },
                )
                connection.execute(
                    text(
                        "UPDATE human_collaboration_state SET revision = revision + 1, "
                        "authorization_count = authorization_count + 1 WHERE "
                        "singleton = 'owner'"
                    )
                )
                self._feed.record(
                    connection,
                    "human_collaboration.capability_authorization_recorded",
                    {
                        "authorization_ref": authorization_ref,
                        "authorization_kind": authorization_kind,
                        "scope_ref": scope_ref,
                        "decision": decision,
                    },
                )
        return self.query_authorization(authorization_ref)

    def query_broad_research_authorization(
        self, quest_ref: str
    ) -> dict[str, object] | None:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT authorization_ref FROM hc_capability_authorizations WHERE "
                    "authorization_kind = 'broad_research' AND quest_ref = "
                    ":quest_ref ORDER BY revision DESC LIMIT 1"
                ),
                {"quest_ref": quest_ref},
            ).first()
        return None if row is None else self.query_authorization(row.authorization_ref)

    def query_authorization(self, authorization_ref: str) -> dict[str, object]:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM hc_capability_authorizations WHERE "
                    "authorization_ref = :authorization_ref"
                ),
                {"authorization_ref": authorization_ref},
            ).first()
            if row is not None:
                verify_authorization_currentness(connection, row)
        if row is None:
            raise OwnerConflict("capability_authorization_not_found")
        return public_authorization_from_row(row)


def verify_authorization_currentness(connection, row) -> None:
    """Verify the receipt-bound monotonic head instead of trusting a flag."""

    if row.authorization_kind == "capability":
        statement = text(
            "SELECT authorization_ref, revision, is_current FROM "
            "hc_capability_authorizations WHERE authorization_kind = "
            "'capability' AND scope_ref = :scope_ref AND capability = :capability "
            "ORDER BY revision, authorization_ref"
        )
        parameters = {"scope_ref": row.scope_ref, "capability": row.capability}
    elif row.authorization_kind == "broad_research":
        statement = text(
            "SELECT authorization_ref, revision, is_current FROM "
            "hc_capability_authorizations WHERE authorization_kind = "
            "'broad_research' AND quest_ref = :quest_ref ORDER BY revision, "
            "authorization_ref"
        )
        parameters = {"quest_ref": row.quest_ref}
    else:
        raise OwnerConflict("capability_authorization_receipt_invalid")
    revisions = connection.execute(statement, parameters).all()
    current_refs = [
        item.authorization_ref for item in revisions if bool(item.is_current)
    ]
    if (
        [int(item.revision) for item in revisions]
        != list(range(1, len(revisions) + 1))
        or not revisions
        or current_refs != [revisions[-1].authorization_ref]
        or bool(row.is_current)
        != (row.authorization_ref == revisions[-1].authorization_ref)
    ):
        raise OwnerConflict("capability_authorization_receipt_invalid")


def public_authorization_from_row(row) -> dict[str, object]:
    """Verify and project one immutable HC authorization record."""

    try:
        target_assertion = decoded_object(row.target_assertion_json)
        requirement = decoded_object(row.requirement_json)
        policy = decoded_object(row.policy_json)
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise OwnerConflict("capability_authorization_receipt_invalid") from error
    expected = _authorization_receipt_hash(
        authorization_ref=row.authorization_ref,
        scope_ref=row.scope_ref,
        authorization_kind=row.authorization_kind,
        revision=int(row.revision),
        initialization_id=row.initialization_id,
        capability=row.capability,
        decision=row.decision,
        target_assertion_hash=row.target_assertion_hash,
        requirement_hash=row.requirement_hash,
        policy_schema_ref=row.policy_schema_ref,
        policy_hash=row.policy_hash,
        basis_preview_ref=row.basis_preview_ref,
        basis_preview_hash=row.basis_preview_hash,
        basis_confirmation_ref=row.basis_confirmation_ref,
        basis_confirmation_hash=row.basis_confirmation_hash,
        quest_ref=row.quest_ref,
        quest_receipt_ref=row.quest_receipt_ref,
        quest_receipt_hash=row.quest_receipt_hash,
    )
    if (
        canonical_hash(target_assertion) != row.target_assertion_hash
        or canonical_hash(requirement) != row.requirement_hash
        or canonical_hash(policy) != row.policy_hash
        or policy.get("schema_ref") != row.policy_schema_ref
        or row.status != row.decision
        or expected != row.receipt_hash
    ):
        raise OwnerConflict("capability_authorization_receipt_invalid")
    return {
        "authorization_ref": row.authorization_ref,
        "scope_ref": row.scope_ref,
        "authorization_kind": row.authorization_kind,
        "revision": int(row.revision),
        "initialization_id": row.initialization_id,
        "capability": row.capability,
        "decision": row.decision,
        "status": row.status,
        "requirement": requirement,
        "target_assertion": target_assertion,
        "policy": policy,
        "policy_hash": row.policy_hash,
        "basis_preview_ref": row.basis_preview_ref,
        "basis_preview_hash": row.basis_preview_hash,
        "confirmation_receipt_ref": row.basis_confirmation_ref,
        "confirmation_receipt_hash": row.basis_confirmation_hash,
        "quest_ref": row.quest_ref,
        "quest_receipt_ref": row.quest_receipt_ref,
        "quest_receipt_hash": row.quest_receipt_hash,
        "is_current": bool(row.is_current),
        "receipt_ref": row.receipt_ref,
        "receipt": AcceptanceReceipt(
            issuer=HC_OWNER,
            kind=(
                "broad_research_authorization"
                if row.authorization_kind == "broad_research"
                else "capability_authorization"
            ),
            receipt_ref=row.receipt_ref,
            subject_ref=row.authorization_ref,
            payload_hash=row.receipt_hash,
        ).as_public_dict(),
        "created_at": float(row.created_at),
    }


def _turn_view_context(row) -> dict[str, object] | None:
    encoded = getattr(row, "view_context_json", None)
    digest = getattr(row, "view_context_hash", None)
    if encoded is None and digest is None:
        return None
    if not isinstance(encoded, str) or not isinstance(digest, str):
        raise OwnerConflict("companion_interaction_invalid")
    context = decoded_object(encoded)
    if canonical_hash(context) != digest:
        raise OwnerConflict("companion_interaction_invalid")
    return context


def _guidance_options(value) -> dict[str, object] | None:
    if value is None:
        return None
    value = _document(value, "guidance_options_invalid")
    if set(value) != {"strength", "work_materials"}:
        raise OwnerConflict("guidance_options_invalid")
    _guidance_strength(value["strength"])
    if value["work_materials"] is not None:
        from meta_research.work_materials import MaterialSubmission
        MaterialSubmission.parse(value["work_materials"])
    _reject_secret_content(value)
    return value


def _turn_guidance_options(row) -> dict[str, object] | None:
    encoded = getattr(row, "guidance_options_json", None)
    digest = getattr(row, "guidance_options_hash", None)
    if encoded is None and digest is None:
        return None
    if not isinstance(encoded, str) or not isinstance(digest, str):
        raise OwnerConflict("companion_interaction_invalid")
    value = _guidance_options(decoded_object(encoded))
    if canonical_hash(value) != digest:
        raise OwnerConflict("companion_interaction_invalid")
    return value


def _public_turn(row) -> dict[str, object]:
    if canonical_hash(row.message) != row.message_hash:
        raise OwnerConflict("companion_interaction_invalid")
    if row.assistant_content is not None and (
        canonical_hash(row.assistant_content) != row.assistant_content_hash
    ):
        raise OwnerConflict("companion_interaction_invalid")
    view_context = _turn_view_context(row)
    guidance_options = _turn_guidance_options(row)
    return {
        "interaction_ref": row.interaction_ref,
        "session_ref": row.session_ref,
        "interaction_kind": "conversation",
        "scope_ref": getattr(row, "scope_ref", None),
        "ordinal": int(row.ordinal),
        "native_session_generation": int(row.native_session_generation),
        "native_session_ref": row.native_session_ref,
        "message": row.message,
        **({} if row.display_message is None else {"display_message": row.display_message}),
        **({} if guidance_options is None else {"guidance_options": guidance_options}),
        **(
            {}
            if view_context is None
            else {"view_context": view_context}
        ),
        "assistant_status": row.assistant_status,
        "assistant_content": row.assistant_content,
        "adapter_kind": row.adapter_kind,
        "reason": None if row.reason_code is None else {"code": row.reason_code},
        "authoritative_effect": False,
        "created_at": float(row.created_at),
        "updated_at": float(row.updated_at),
    }


def _guidance_receipt_hash(
    constraint_ref: str, scope_ref: str, revision: int, guidance_hash: str
) -> str:
    return canonical_hash(
        {
            "schema_ref": GUIDANCE_RECEIPT_SCHEMA,
            "issuer": HC_OWNER,
            "constraint_ref": constraint_ref,
            "scope_ref": scope_ref,
            "revision": revision,
            "guidance_hash": guidance_hash,
        }
    )


def guidance_binding_from_row(row) -> dict[str, object]:
    try:
        guidance = decoded_object(row.guidance_json)
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise OwnerConflict("guidance_binding_invalid") from error
    if (
        canonical_hash(guidance) != row.guidance_hash
        or row.receipt_hash
        != _guidance_receipt_hash(
            row.constraint_ref,
            row.scope_ref,
            int(row.revision),
            row.guidance_hash,
        )
    ):
        raise OwnerConflict("guidance_binding_invalid")
    return {
        "schema_ref": "meta-research/active-guidance-binding/v1",
        "issuer": HC_OWNER,
        "constraint_ref": row.constraint_ref,
        "scope_ref": row.scope_ref,
        "revision": int(row.revision),
        "guidance": guidance,
        "guidance_hash": row.guidance_hash,
        "receipt_ref": row.receipt_ref,
        "receipt_hash": row.receipt_hash,
    }


def _authorization_receipt_hash(
    *,
    authorization_ref: str,
    scope_ref: str,
    authorization_kind: str,
    revision: int,
    initialization_id: str | None,
    capability: str | None,
    decision: str,
    target_assertion_hash: str,
    requirement_hash: str,
    policy_schema_ref: str,
    policy_hash: str,
    basis_preview_ref: str | None,
    basis_preview_hash: str | None,
    basis_confirmation_ref: str,
    basis_confirmation_hash: str,
    quest_ref: str | None,
    quest_receipt_ref: str | None,
    quest_receipt_hash: str | None,
) -> str:
    return canonical_hash(
        {
            "schema_ref": AUTHORIZATION_RECEIPT_SCHEMA,
            "issuer": HC_OWNER,
            "authorization_ref": authorization_ref,
            "scope_ref": scope_ref,
            "authorization_kind": authorization_kind,
            "revision": revision,
            "initialization_id": initialization_id,
            "capability": capability,
            "decision": decision,
            "status": decision,
            "target_assertion_hash": target_assertion_hash,
            "requirement_hash": requirement_hash,
            "policy_schema_ref": policy_schema_ref,
            "policy_hash": policy_hash,
            "basis_preview_ref": basis_preview_ref,
            "basis_preview_hash": basis_preview_hash,
            "basis_confirmation_ref": basis_confirmation_ref,
            "basis_confirmation_hash": basis_confirmation_hash,
            "quest_ref": quest_ref,
            "quest_receipt_ref": quest_receipt_ref,
            "quest_receipt_hash": quest_receipt_hash,
        }
    )


def _expected_proposal_hash(value: str) -> str:
    value = _text(value, "agent_proposal_stale", 64)
    if len(value) != 64 or any(
        character not in "0123456789abcdef" for character in value
    ):
        raise OwnerConflict("agent_proposal_stale")
    return value


def _proposal_for_conversion(
    connection,
    *,
    proposal_ref: str,
    expected_scope_ref: str,
    expected_proposal_hash: str,
):
    row = connection.execute(
        text(
            "SELECT * FROM hc_agent_proposals WHERE proposal_ref = :proposal_ref"
        ),
        {"proposal_ref": proposal_ref},
    ).first()
    if row is None:
        raise OwnerConflict("agent_proposal_stale")
    try:
        proposal = decoded_object(row.proposal_json)
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise OwnerConflict("agent_proposal_invalid") from error
    if canonical_hash(proposal) != row.proposal_hash:
        raise OwnerConflict("agent_proposal_invalid")
    if (
        row.status != "proposed"
        or row.scope_ref != expected_scope_ref
        or row.proposal_hash != expected_proposal_hash
    ):
        raise OwnerConflict("agent_proposal_stale")
    return row, proposal


def _mark_proposal_converted(connection, row) -> None:
    updated = connection.execute(
        text(
            "UPDATE hc_agent_proposals SET status = 'converted' WHERE "
            "proposal_ref = :proposal_ref AND status = 'proposed'"
        ),
        {"proposal_ref": row.proposal_ref},
    )
    if updated.rowcount != 1:
        raise OwnerConflict("agent_proposal_stale")


def _collaboration_command(
    connection, idempotency_key: str, command_kind: str, request_hash: str
) -> str | None:
    row = connection.execute(
        text(
            "SELECT * FROM hc_collaboration_commands WHERE idempotency_key = "
            ":idempotency_key"
        ),
        {"idempotency_key": idempotency_key},
    ).first()
    if row is None:
        return None
    if row.command_kind != command_kind or row.request_hash != request_hash:
        raise OwnerConflict("idempotency_conflict")
    return cast(str, row.result_ref)


def _record_collaboration_command(
    connection,
    idempotency_key: str,
    command_kind: str,
    request_hash: str,
    result_ref: str,
) -> None:
    connection.execute(
        text(
            "INSERT INTO hc_collaboration_commands (idempotency_key, command_kind, "
            "request_hash, result_ref, recorded_at) VALUES (:idempotency_key, "
            ":command_kind, :request_hash, :result_ref, :recorded_at)"
        ),
        {
            "idempotency_key": idempotency_key,
            "command_kind": command_kind,
            "request_hash": request_hash,
            "result_ref": result_ref,
            "recorded_at": time.time(),
        },
    )


def _advance_hc(
    connection,
    feed: DurableFeed,
    event_type: str,
    payload: dict[str, object],
) -> None:
    connection.execute(
        text(
            "UPDATE human_collaboration_state SET revision = revision + 1 WHERE "
            "singleton = 'owner'"
        )
    )
    feed.record(connection, event_type, payload)


def _idempotency_key(value: str) -> None:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 128
        or contains_secret(value)
    ):
        raise OwnerConflict("idempotency_key_invalid")


def _current_owner_revisions(
    connection, owners: tuple[str, ...]
) -> dict[str, int]:
    fields = {
        # Capability previews historically bind the authorization head rather
        # than unrelated Companion/command activity on HC's global revision.
        "human_collaboration": ("human_collaboration_state", "authorization_count"),
        "advancement_engine": ("advancement_engine_state", "revision"),
        "agent_runtime": ("agent_runtime_state", "revision"),
        "research_graph": ("research_graph_state", "revision"),
        "research_memory": ("research_memory_state", "revision"),
    }
    if any(owner not in fields for owner in owners):
        raise OwnerConflict("command_owner_preview_invalid")
    return {
        owner: int(
            connection.execute(
                text(
                    f"SELECT {fields[owner][1]} FROM {fields[owner][0]} "
                    "WHERE singleton = 'owner'"
                )
            ).scalar_one()
        )
        for owner in owners
    }


def _scope_ref(value: object, code: str) -> str:
    normalized = _text(value, code, 128)
    if contains_secret(normalized) or re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:/-]*", normalized
    ) is None:
        raise OwnerConflict(code)
    return normalized


def _text(value: object, code: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise OwnerConflict(code)
    return value.strip()


def _document(
    value: object, code: str, *, max_bytes: int = 64 * 1024
) -> dict[str, object]:
    if not isinstance(value, dict) or not value:
        raise OwnerConflict(code)
    try:
        encoded = canonical_json(value)
        if len(encoded.encode("utf-8")) > max_bytes:
            raise ValueError("too large")
        return cast(dict[str, object], json.loads(encoded))
    except (TypeError, ValueError) as error:
        raise OwnerConflict(code) from error


def _reject_secret_content(value: object) -> None:
    if contains_secret(value):
        raise OwnerConflict("human_collaboration_secret_forbidden")


def _guidance_strength(strength: int) -> None:
    if type(strength) is not int or not 1 <= strength <= 5:
        raise OwnerConflict("guidance_strength_invalid")


def _formal_guidance(guidance: dict[str, object], strength: int) -> dict[str, object]:
    _guidance_strength(strength)
    original = guidance.get("text")
    if not isinstance(original, str) or not original.strip():
        raise OwnerConflict("soft_constraint_text_required")
    document = {**guidance, "strength": strength}
    if len(canonical_json(document).encode("utf-8")) > GUIDANCE_DOCUMENT_MAX_BYTES:
        raise OwnerConflict("guidance_document_too_large")
    _reject_secret_content(document)
    return document


def _confirmed_guidance(connection, scope_ref, guidance, strength) -> None:
    required = {"text", "assistant_understanding", "applies_to", "semantic_scope",
                "strength", "preserve_conditions", "work_materials"}
    if not required.issubset(guidance) or guidance.get("proposal_kind") != "soft_constraint":
        raise OwnerConflict("guidance_confirmation_required")
    if guidance["strength"] != strength:
        raise OwnerConflict("guidance_confirmation_stale")
    _guidance_strength(guidance["strength"])
    _text(guidance["assistant_understanding"], "guidance_understanding_required", 8000)
    for field, maximum in (("applies_to", 2000), ("preserve_conditions", 4000)):
        values = guidance[field]
        if (not isinstance(values, list) or len(values) > 20
                or (field == "applies_to" and not values)):
            raise OwnerConflict("guidance_confirmation_required")
        for value in values:
            _text(value, "guidance_confirmation_required", maximum)
    if not scope_ref.startswith("quest:"):
        raise OwnerConflict("guidance_quest_required")
    quest_ref = scope_ref.removeprefix("quest:")
    from meta_research.owners.human_guidance import validate_guidance_scope
    scope = validate_guidance_scope(connection, quest_ref, guidance["semantic_scope"])
    materials = guidance["work_materials"]
    if materials is not None:
        from meta_research.work_materials import MaterialSubmission
        receiver = MaterialSubmission.parse(materials).receiver
        if (receiver.get("kind") not in {"current", "quest"} or receiver.get("quest_ref") != quest_ref
                or (receiver.get("kind") == "current" and scope.get("question_ref") is not None
                    and receiver.get("question_ref") != scope["question_ref"])):
            raise OwnerConflict("material_receiver_invalid")
    _formal_guidance(guidance, strength)


def _create_formal_guidance(
    connection, *, scope_ref, guidance, strength, source_proposal_ref, idempotency_key,
):
    document = _formal_guidance(guidance, strength)
    constraint_ref = new_ref("soft_constraint")
    receipt_ref = new_ref("hc_receipt")
    guidance_hash = canonical_hash(document)
    connection.execute(text(
        "INSERT INTO hc_soft_constraints (constraint_ref,scope_ref,source_proposal_ref,"
        "revision,guidance_json,guidance_hash,status,receipt_ref,receipt_hash,"
        "idempotency_key,created_at,updated_at) VALUES (:constraint_ref,:scope_ref,"
        ":source_proposal_ref,1,:guidance_json,:guidance_hash,'active',:receipt_ref,"
        ":receipt_hash,:idempotency_key,:now,:now)"
    ), {"constraint_ref": constraint_ref, "scope_ref": scope_ref,
        "source_proposal_ref": source_proposal_ref, "guidance_json": canonical_json(document),
        "guidance_hash": guidance_hash, "receipt_ref": receipt_ref,
        "receipt_hash": _guidance_receipt_hash(constraint_ref, scope_ref, 1, guidance_hash),
        "idempotency_key": idempotency_key, "now": time.time()})
    return constraint_ref
