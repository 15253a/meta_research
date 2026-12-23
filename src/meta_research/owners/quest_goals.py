from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Callable

from sqlalchemy import text

from meta_research.errors import ContractViolation, InvariantViolation
from meta_research.owners.common import (
    OwnerConflict,
    canonical_hash,
    canonical_json,
    decoded_object,
    deterministic_short_ref,
    new_ref,
)
from meta_research.quest_goal import (
    GOAL_DIRECTION_SCHEMA_REF,
    GOAL_REVISION_RECEIPT_KIND,
    EvolutionDecision,
    EvolutionSubmission,
    ResearchRoot,
    WorkDecision,
    WorkHandle,
    parse_evolution_decision,
    parse_research_root,
    work_basis,
)
from meta_research.runtime_conditions import (
    read_runtime_conditions_in_transaction,
)


_RG_OWNER = "research_graph"
COMPLETION_CONDITION_SOURCE_FIELDS = {
    "runtime_conditions_revision", "conditions_snapshot_ref", "conditions_snapshot_hash",
}


def completion_condition_source(connection, reasoning) -> dict[str, str]:
    row = connection.execute(text(
        "SELECT * FROM hc_reasoning_completion_conditions WHERE submission_ref=:ref"
    ), {"ref": reasoning.submission_ref}).first()
    if row is None:
        return {}
    binding = decoded_object(row.binding_json)
    scope = binding.get("scope")
    guidance = binding.get("guidance_binding")
    if (canonical_hash(binding) != row.binding_hash
            or not isinstance(scope, dict) or not isinstance(guidance, dict)
            or scope.get("root_kind") != "reasoning"
            or scope.get("run_ref") != reasoning.run_ref
            or scope.get("attempt_ref") != reasoning.attempt_ref
            or scope.get("fence_ref") != reasoning.fence_ref
            or binding.get("payload_hash") != reasoning.payload_hash):
        raise OwnerConflict("candidate_completion_conditions_invalid")
    snapshot = connection.execute(text(
        "SELECT * FROM hc_guidance_snapshots WHERE snapshot_ref=:ref"
    ), {"ref": guidance.get("snapshot_ref")}).first()
    if snapshot is None:
        raise OwnerConflict("candidate_completion_conditions_invalid")
    payload = decoded_object(snapshot.snapshot_json)
    direction = payload.get("direction_cut")
    candidate = decoded_object(reasoning.transition_json)
    if (canonical_hash(payload) != snapshot.snapshot_hash
            or guidance != {
                "identity": payload.get("identity"),
                "quest_ref": payload.get("quest_ref"),
                "snapshot_ref": snapshot.snapshot_ref,
                "snapshot_hash": snapshot.snapshot_hash,
            }
            or not isinstance(direction, dict)
            or payload.get("quest_ref") != candidate.get("current_quest_ref")
            or direction.get("conditions") != binding.get("conditions")):
        raise OwnerConflict("candidate_completion_conditions_invalid")
    conditions = binding["conditions"]
    runtime = conditions["runtime_conditions"]
    frozen = read_runtime_conditions_in_transaction(
        connection, str(guidance["quest_ref"]), revision=str(runtime["revision"])
    )
    if frozen != runtime:
        raise OwnerConflict("candidate_completion_conditions_invalid")
    return {
        "runtime_conditions_revision": frozen["revision"],
        "conditions_snapshot_ref": snapshot.snapshot_ref,
        "conditions_snapshot_hash": snapshot.snapshot_hash,
    }


def initial_goal_revision_ref(row) -> str:
    return deterministic_short_ref(
        "goal_rev",
        {
            "quest_ref": row.quest_ref,
            "draft_revision": int(row.draft_revision),
            "draft_hash": row.draft_hash,
        },
    )


def evolved_goal_revision_ref(
    *,
    quest_ref: str,
    parent_ref: str,
    sequence: int,
    decision_hash: str,
    author_hash: str,
) -> str:
    return deterministic_short_ref(
        "goal_rev",
        {
            "quest_ref": quest_ref,
            "parent_ref": parent_ref,
            "sequence": int(sequence),
            "decision_hash": decision_hash,
            "author_hash": author_hash,
        },
    )


def _goal_work_intent_ref(revision_ref: str, work_ref: str) -> str:
    return deterministic_short_ref(
        "goal_work_intent",
        {"revision_ref": revision_ref, "work_ref": work_ref},
    )


def _normalize_background(value: object) -> str:
    return value if isinstance(value, str) else ""


def resolve_effective_quest_goal(
    research_graph: object,
    quest_ref: str,
    *,
    fallback_draft: dict[str, object] | None = None,
) -> dict[str, object]:
    """Single source of truth for current effective Quest Goal fields including ``background``."""
    query_goal = getattr(research_graph, "query_current_quest_goal_revision", None)
    goal_binding = query_goal(quest_ref) if callable(query_goal) else None
    draft = fallback_draft if isinstance(fallback_draft, dict) else {}
    if isinstance(goal_binding, dict):
        raw_goal_doc = goal_binding.get("goal")
        goal_doc = raw_goal_doc if isinstance(raw_goal_doc, dict) else draft
        goal_revision_ref = (
            goal_binding.get("goal_revision_ref")
            if isinstance(raw_goal_doc, dict)
            else None
        )
        if "background" in goal_binding:
            background = _normalize_background(goal_binding.get("background"))
        elif "background" in goal_doc:
            background = _normalize_background(goal_doc.get("background"))
        else:
            background = _normalize_background(
                goal_doc.get("background_and_initial_direction")
            )
    else:
        goal_doc = draft
        goal_revision_ref = None
        if "background" in goal_doc:
            background = _normalize_background(goal_doc.get("background"))
        else:
            background = _normalize_background(
                goal_doc.get("background_and_initial_direction")
            )
    return {
        "goal_revision_ref": goal_revision_ref,
        "goal": goal_doc.get("goal"),
        "completion_criteria": goal_doc.get("completion_criteria"),
        "background": background,
    }


def initial_goal_binding(row) -> dict[str, object]:
    try:
        goal = decoded_object(row.goal_json)
    except (TypeError, ValueError) as error:
        raise InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            message="Persisted initial quest goal JSON is corrupted.",
            legacy_code="quest_goal_revision_invalid",
        ) from error
    if not isinstance(goal, dict) or canonical_hash(goal) != row.draft_hash:
        raise InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            message="Persisted initial quest goal hash mismatch.",
            legacy_code="quest_goal_revision_invalid",
        )
    identity = {
        "quest_ref": row.quest_ref,
        "draft_revision": int(row.draft_revision),
        "draft_hash": row.draft_hash,
    }
    return {
        "kind": "QuestGoalRevision",
        "goal_revision_ref": initial_goal_revision_ref(row),
        **identity,
        "goal": goal,
        "background": _normalize_background(goal.get("background_and_initial_direction")),
        "rg_quest_acceptance_receipt_ref": row.receipt_ref,
    }


def seed_goal_head(connection, *, quest_ref: str, revision_ref: str) -> None:
    connection.execute(
        text(
            "INSERT INTO rg_quest_goal_heads "
            "(quest_ref,current_revision_ref,current_sequence,status,updated_at) "
            "VALUES (:quest_ref,:revision_ref,0,'open',:now)"
        ),
        {"quest_ref": quest_ref, "revision_ref": revision_ref, "now": time.time()},
    )


def query_goal_revision_in_transaction(
    connection, *, quest_ref: str, revision_ref: str | None = None
) -> dict[str, object] | None:
    quest = connection.execute(
        text("SELECT * FROM rg_quests WHERE quest_ref=:quest_ref"),
        {"quest_ref": quest_ref},
    ).first()
    if quest is None:
        return None
    initial = initial_goal_binding(quest)
    if revision_ref is None:
        head = connection.execute(
            text("SELECT * FROM rg_quest_goal_heads WHERE quest_ref=:quest_ref"),
            {"quest_ref": quest_ref},
        ).first()
        if head is None:
            raise OwnerConflict("quest_goal_head_missing")
        revision_ref = head.current_revision_ref
    if revision_ref == initial["goal_revision_ref"]:
        return initial
    row = connection.execute(
        text(
            "SELECT * FROM rg_quest_goal_revisions WHERE quest_ref=:quest_ref "
            "AND revision_ref=:revision_ref"
        ),
        {"quest_ref": quest_ref, "revision_ref": revision_ref},
    ).first()
    if row is None:
        return None
    return _evolved_goal_binding(row, quest)


def query_goal_revision_by_ref_in_transaction(
    connection, revision_ref: str
) -> dict[str, object] | None:
    row = connection.execute(
        text(
            "SELECT quest_ref FROM rg_quest_goal_revisions WHERE "
            "revision_ref=:revision_ref"
        ),
        {"revision_ref": revision_ref},
    ).first()
    if row is not None:
        return query_goal_revision_in_transaction(
            connection, quest_ref=row.quest_ref, revision_ref=revision_ref
        )
    quest = connection.execute(
        text("SELECT * FROM rg_quests WHERE initial_goal_revision_ref=:revision_ref"),
        {"revision_ref": revision_ref},
    ).first()
    if quest is not None and initial_goal_revision_ref(quest) == revision_ref:
        return initial_goal_binding(quest)
    return None


def _evolved_goal_binding(row, quest) -> dict[str, object]:
    try:
        decision = decoded_object(row.decision_json)
        author = decoded_object(row.author_json)
        cause = decoded_object(row.cause_json)
        receipt = decoded_object(row.receipt_json)
    except (TypeError, ValueError) as error:
        raise InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            message="Persisted evolved quest goal revision JSON is corrupted.",
            legacy_code="quest_goal_revision_invalid",
        ) from error
    if (
        not isinstance(decision, dict)
        or not isinstance(author, dict)
        or not isinstance(cause, dict)
        or not isinstance(receipt, dict)
        or canonical_hash(decision) != row.decision_hash
        or canonical_hash(author) != row.author_hash
        or canonical_hash(cause) != row.cause_hash
        or canonical_hash(receipt) != row.receipt_hash
        or decision.get("expected_revision") != row.parent_ref
        or decision.get("cause") != cause
    ):
        raise InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            message="Persisted evolved quest goal revision failed integrity verification.",
            legacy_code="quest_goal_revision_invalid",
        )
    replacement = decision.get("replacement")
    if not isinstance(replacement, dict):
        raise InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            message="Persisted evolved quest goal replacement is malformed.",
            legacy_code="quest_goal_revision_invalid",
        )
    binding = {
        "kind": "QuestGoalRevision",
        "goal_revision_ref": row.revision_ref,
        "quest_ref": row.quest_ref,
        "draft_revision": int(quest.draft_revision),
        "draft_hash": quest.draft_hash,
        "goal": replacement,
        "background": _normalize_background(replacement.get("background")),
        "rg_quest_acceptance_receipt_ref": quest.receipt_ref,
        "origin": "evolution",
        "sequence": int(row.sequence),
        "parent_ref": row.parent_ref,
        "criteria_review": decision.get("criteria_review"),
        "judgment": decision.get("judgment"),
        "following_direction": decision.get("following_direction"),
        "author": author,
        "cause": cause,
        "receipt": receipt,
    }
    expected_receipt = _goal_receipt(
        receipt_ref=row.receipt_ref,
        revision_ref=row.revision_ref,
        quest_ref=row.quest_ref,
        parent_ref=row.parent_ref,
        sequence=int(row.sequence),
        decision_hash=row.decision_hash,
        author_hash=row.author_hash,
        cause_hash=row.cause_hash,
    )
    if receipt != expected_receipt:
        raise InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            message="Persisted evolved quest goal receipt hash does not match ledger.",
            legacy_code="quest_goal_revision_invalid",
        )
    return binding


def _goal_receipt(
    *,
    receipt_ref: str,
    revision_ref: str,
    quest_ref: str,
    parent_ref: str,
    sequence: int,
    decision_hash: str,
    author_hash: str,
    cause_hash: str,
) -> dict[str, object]:
    payload = {
        "quest_ref": quest_ref,
        "parent_ref": parent_ref,
        "sequence": sequence,
        "decision_hash": decision_hash,
        "author_hash": author_hash,
        "cause_hash": cause_hash,
    }
    return {
        "status": "accepted",
        "issuer": _RG_OWNER,
        "kind": GOAL_REVISION_RECEIPT_KIND,
        "receipt_ref": receipt_ref,
        "subject_ref": revision_ref,
        "payload_hash": canonical_hash(payload),
    }


def verify_goal_revision_ancestry_in_transaction(
    connection, binding: dict[str, object]
) -> None:
    """Verify the immutable revision chain behind one public goal binding."""

    quest_ref = binding.get("quest_ref")
    revision_ref = binding.get("goal_revision_ref")
    quest = connection.execute(
        text("SELECT * FROM rg_quests WHERE quest_ref=:quest_ref"),
        {"quest_ref": quest_ref},
    ).first()
    if quest is None:
        raise OwnerConflict("quest_goal_revision_invalid")
    initial_ref = initial_goal_revision_ref(quest)
    if revision_ref == initial_ref:
        if binding != initial_goal_binding(quest):
            raise OwnerConflict("quest_goal_revision_invalid")
        return
    row = connection.execute(
        text(
            "SELECT * FROM rg_quest_goal_revisions WHERE quest_ref=:quest_ref "
            "AND revision_ref=:revision_ref"
        ),
        {"quest_ref": quest_ref, "revision_ref": revision_ref},
    ).first()
    if row is None or int(row.sequence) < 1:
        raise OwnerConflict("quest_goal_revision_invalid")
    try:
        decision = parse_evolution_decision(decoded_object(row.decision_json))
        author = parse_research_root(decoded_object(row.author_json))
    except (TypeError, ValueError, OwnerConflict) as error:
        raise InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            message="Persisted quest goal revision JSON is corrupted.",
            legacy_code="quest_goal_revision_invalid",
        ) from error
    if int(row.sequence) == 1:
        expected_parent = initial_ref
    else:
        parent = connection.execute(
            text(
                "SELECT revision_ref FROM rg_quest_goal_revisions WHERE "
                "quest_ref=:quest_ref AND sequence=:sequence"
            ),
            {"quest_ref": quest_ref, "sequence": int(row.sequence) - 1},
        ).first()
        expected_parent = None if parent is None else parent.revision_ref
    expected_ref = evolved_goal_revision_ref(
        quest_ref=str(quest_ref),
        parent_ref=str(row.parent_ref),
        sequence=int(row.sequence),
        decision_hash=canonical_hash(decision.as_dict()),
        author_hash=canonical_hash(author.as_dict()),
    )
    if (
        expected_parent is None
        or row.parent_ref != expected_parent
        or decision.expected_revision != expected_parent
        or row.revision_ref != expected_ref
    ):
        raise InvariantViolation(
            "invariant.violated",
            detail_kind="ancestor_corrupt",
            message="Persisted quest goal revision ancestry hash is inconsistent.",
            legacy_code="quest_goal_revision_invalid",
        )
class QuestGoalOwnerMixin:
    def query_runtime_conditions_revision(self, quest_ref: str) -> str:
        with self._database.read() as connection:
            return read_runtime_conditions_in_transaction(connection, quest_ref)["revision"]

    def query_current_quest_goal_revision(
        self, quest_ref: str
    ) -> dict[str, object] | None:
        if not isinstance(quest_ref, str) or not quest_ref.strip() or len(quest_ref) > 128:
            raise ContractViolation(
                "input.invalid",
                path="quest_ref",
                expected="non-empty quest_ref string (<= 128 chars)",
                message="quest_ref must be a non-empty string.",
                legacy_code="quest_goal_revision_invalid",
            )
        with self._database.read() as connection:
            binding = query_goal_revision_in_transaction(
                connection, quest_ref=quest_ref
            )
        if binding is not None:
            self.verify_quest_goal_revision(binding)
        return binding

    def query_quest_goal_revision(
        self, revision_ref: str
    ) -> dict[str, object] | None:
        if not isinstance(revision_ref, str) or not revision_ref.strip() or len(revision_ref) > 128:
            raise ContractViolation(
                "input.invalid",
                path="revision_ref",
                expected="non-empty revision_ref string (<= 128 chars)",
                message="revision_ref must be a non-empty string.",
                legacy_code="quest_goal_revision_invalid",
            )
        with self._database.read() as connection:
            binding = query_goal_revision_by_ref_in_transaction(
                connection, revision_ref
            )
        if binding is not None:
            self.verify_quest_goal_revision(binding)
        return binding

    def query_quest_goal_revision_detail(
        self, revision_ref: str, *, quest_ref: str | None = None
    ) -> dict[str, object] | None:
        if quest_ref is not None:
            if (
                not isinstance(quest_ref, str)
                or not quest_ref
                or not isinstance(revision_ref, str)
                or not revision_ref
            ):
                return None
            with self._database.read_snapshot() as connection:
                binding = query_goal_revision_in_transaction(
                    connection, quest_ref=quest_ref, revision_ref=revision_ref
                )
                if binding is None:
                    return None
                verify_goal_revision_ancestry_in_transaction(connection, binding)
                return self._quest_goal_revision_detail_in_transaction(connection, binding)
        binding = self.query_quest_goal_revision(revision_ref)
        if binding is None:
            return None
        with self._database.read() as connection:
            return self._quest_goal_revision_detail_in_transaction(
                connection, binding
            )

    def verify_quest_goal_revision(self, binding: dict[str, object]) -> None:
        if not isinstance(binding, dict) or binding.get("kind") != "QuestGoalRevision":
            raise OwnerConflict("quest_goal_revision_invalid")
        quest_ref = binding.get("quest_ref")
        revision_ref = binding.get("goal_revision_ref")
        _required_ref(quest_ref, "quest_goal_revision_invalid")
        _required_ref(revision_ref, "quest_goal_revision_invalid")
        with self._database.read() as connection:
            stored = query_goal_revision_in_transaction(
                connection, quest_ref=quest_ref, revision_ref=revision_ref
            )
            if stored == binding:
                verify_goal_revision_ancestry_in_transaction(connection, binding)
        if stored != binding:
            raise OwnerConflict("quest_goal_revision_invalid")
        accepted = self.query_quest_by_ref(quest_ref)
        if accepted is None:
            raise OwnerConflict("quest_goal_revision_invalid")

    def assert_current_quest_goal_revision(
        self, binding: dict[str, object], *, connection=None
    ) -> None:
        if not isinstance(binding, dict):
            raise OwnerConflict("quest_goal_revision_invalid")
        quest_ref = binding.get("quest_ref")
        revision_ref = binding.get("goal_revision_ref")
        _required_ref(quest_ref, "quest_goal_revision_invalid")
        _required_ref(revision_ref, "quest_goal_revision_invalid")

        def verify(current_connection) -> None:
            stored = query_goal_revision_in_transaction(
                current_connection, quest_ref=quest_ref, revision_ref=revision_ref
            )
            head = current_connection.execute(
                text(
                    "SELECT current_revision_ref,status FROM rg_quest_goal_heads "
                    "WHERE quest_ref=:quest_ref"
                ),
                {"quest_ref": quest_ref},
            ).first()
            if (
                stored != binding
                or head is None
                or head.current_revision_ref != revision_ref
                or head.status != "open"
            ):
                raise OwnerConflict("quest_completion_goal_stale")

        if connection is not None:
            verify(connection)
        else:
            with self._database.read() as current_connection:
                verify(current_connection)

    def freeze_quest_direction(
        self, *, connection, quest_ref: str, author: ResearchRoot
    ) -> dict[str, object]:
        current = query_goal_revision_in_transaction(
            connection, quest_ref=quest_ref
        )
        if current is None:
            raise OwnerConflict("quest_goal_revision_not_found")
        conditions = self._quest_goal_conditions_in_transaction(
            connection, quest_ref=quest_ref,
            revision_ref=str(current["goal_revision_ref"]),
        )
        work = work_basis(
            self._quest_goal_work_in_transaction(
                connection, quest_ref=quest_ref, author=author
            )
        )
        return {
            "schema_ref": GOAL_DIRECTION_SCHEMA_REF,
            "quest_ref": quest_ref,
            "goal": current,
            "conditions": conditions,
            "work": work,
        }

    def reconcile_quest_goal_evolution(
        self,
        *,
        quest_ref: str,
        run_ref: str,
        effect_id: str,
    ) -> dict[str, object] | None:
        _required_ref(quest_ref, "quest_goal_quest_invalid")
        _required_ref(run_ref, "goal_evolution_run_invalid")
        _required_ref(effect_id, "goal_evolution_effect_invalid", maximum=128)
        effect_key = _goal_effect_key(
            quest_ref=quest_ref,
            run_ref=run_ref,
            effect_id=effect_id,
        )
        with self._database.read() as connection:
            row = connection.execute(
                text("SELECT * FROM rg_goal_evolution_effects WHERE effect_key=:effect_key"),
                {"effect_key": effect_key},
            ).first()
        if row is None:
            return None
        try:
            receipt = decoded_object(row.receipt_json)
        except (TypeError, ValueError) as error:
            from meta_research.errors import InvariantViolation

            raise InvariantViolation(
                "invariant.violated",
                detail_kind="corrupt_ledger",
                message="Stored goal evolution receipt JSON is invalid.",
            ) from error
        if canonical_hash(receipt) != row.receipt_hash:
            from meta_research.errors import InvariantViolation

            raise InvariantViolation(
                "invariant.violated",
                detail_kind="corrupt_ledger",
                message="Stored goal evolution receipt hash does not match stored receipt.",
            )
        return {**receipt, "replayed": True}

    def evolve_quest_goal(
        self,
        *,
        author: ResearchRoot,
        quest_ref: str,
        direction_cut: dict[str, object],
        effect_id: str,
        decision: EvolutionSubmission | EvolutionDecision,
        reconcile: bool = False,
    ) -> dict[str, object]:
        _required_ref(effect_id, "goal_evolution_effect_invalid", maximum=128)
        if (
            not isinstance(direction_cut, dict)
            or direction_cut.get("schema_ref") != GOAL_DIRECTION_SCHEMA_REF
            or direction_cut.get("quest_ref") != quest_ref
        ):
            raise OwnerConflict("goal_direction_cut_invalid")
        is_submission = isinstance(decision, EvolutionSubmission)
        command = {
            "quest_ref": quest_ref,
            "author": author.as_dict(),
            "direction_cut": direction_cut,
            "decision": decision.as_dict(),
        }
        effect_key = _goal_effect_key(
            quest_ref=quest_ref,
            run_ref=author.run_ref,
            effect_id=effect_id,
        )
        preverified_assets: dict[str, tuple[object | None, OwnerConflict | None]] = {}
        if not reconcile:
            memory = getattr(self, "_quest_goal_research_memory", None)
            if memory is not None:
                version_refs = {
                    asset["version_ref"]
                    for item in decision.arrangements
                    if item.kind == "stop" and item.retention.get("kind") == "selected"
                    for asset in item.retention["assets"]
                }
                for version_ref in version_refs:
                    accepted = memory.query_asset_version(version_ref)
                    verify_error: OwnerConflict | None = None
                    if accepted is not None:
                        try:
                            verifier = getattr(memory, "verify_managed_asset_content", None)
                            if callable(verifier):
                                verifier(version_ref)
                            else:
                                content = memory.read_asset_entry_text(version_ref)
                                if hashlib.sha256(content.encode("utf-8")).hexdigest() != accepted.content_hash:
                                    verify_error = OwnerConflict("goal_retained_asset_invalid")
                        except OwnerConflict as error:
                            verify_error = error
                    preverified_assets[version_ref] = (accepted, verify_error)
        with self._database.fenced_write() as connection:
            replay = _goal_effect_replay(connection, effect_key, command)
            if replay is not None:
                return {**replay, "replayed": True}
            if reconcile:
                raise OwnerConflict("goal_evolution_effect_not_found")
            head = connection.execute(
                text(
                    "SELECT * FROM rg_quest_goal_heads WHERE quest_ref=:quest_ref"
                ),
                {"quest_ref": quest_ref},
            ).first()
            if head is None or head.status != "open":
                raise OwnerConflict("quest_goal_closed")
            current = query_goal_revision_in_transaction(
                connection, quest_ref=quest_ref
            )
            current_conditions = self._quest_goal_conditions_in_transaction(
                connection,
                quest_ref=quest_ref,
                revision_ref=head.current_revision_ref,
            )
            live_handles = self._quest_goal_work_in_transaction(
                connection, quest_ref=quest_ref, author=author
            )
            current_work = work_basis(live_handles)
            if (
                current is None
                or direction_cut.get("goal") != current
                or decision.expected_revision != head.current_revision_ref
            ):
                raise OwnerConflict("goal_evolution_basis_stale")
            if not is_submission and (
                direction_cut.get("conditions") != current_conditions
                or direction_cut.get("work") != current_work
                or decision.conditions_basis != current_conditions["basis_ref"]
                or decision.work_basis != current_work["basis_ref"]
                or decision.conditions.get("runtime_conditions_ref")
                != current_conditions["runtime_conditions"]["revision"]
            ):
                raise OwnerConflict("goal_evolution_basis_stale")
            handles = {item.work_ref: item for item in live_handles}
            if is_submission:
                resolved_arrangements = self._resolve_submission_arrangements(
                    connection,
                    parent_ref=head.current_revision_ref,
                    live_handles=live_handles,
                    handles=handles,
                    submissions=decision.arrangements,
                )
            else:
                decisions = {item.work.work_ref: item for item in decision.arrangements}
                if set(decisions) != set(handles) or any(
                    item.work != handles[work_ref]
                    for work_ref, item in decisions.items()
                ):
                    raise OwnerConflict("goal_work_coverage_invalid")
                resolved_arrangements = list(decision.arrangements)
            _validate_arrangement_kinds(tuple(resolved_arrangements))
            cause = self._verify_goal_cause_in_transaction(
                connection,
                quest_ref=quest_ref,
                author=author,
                direction_cut=direction_cut,
                cause=decision.cause,
            )
            conditions, expanded_conditions_review = self._verify_goal_conditions_in_transaction(
                connection,
                quest_ref=quest_ref,
                author=author,
                parent_ref=head.current_revision_ref,
                cause=cause,
                conditions=decision.conditions,
                current_conditions=current_conditions,
            )
            expanded_arrangements = (
                self._expand_goal_arrangements_retention(
                    resolved_arrangements, preverified_assets=preverified_assets
                )
                if is_submission
                else tuple(resolved_arrangements)
            )
            self._verify_goal_retention_in_transaction(
                connection,
                quest_ref=quest_ref,
                decisions=expanded_arrangements,
                preverified_assets=preverified_assets,
            )
            # Copy-expand background from parent without mutating command/decision hash.
            expanded_replacement = dict(decision.replacement)
            if "background" not in expanded_replacement:
                expanded_replacement["background"] = _normalize_background(current.get("background"))
            expanded_decision = (
                EvolutionDecision(
                    expected_revision=str(head.current_revision_ref),
                    conditions_basis=str(current_conditions["basis_ref"]),
                    work_basis=str(current_work["basis_ref"]),
                    cause=cause,
                    replacement=expanded_replacement,
                    criteria_review=decision.criteria_review,
                    judgment=decision.judgment,
                    conditions=expanded_conditions_review,
                    arrangements=expanded_arrangements,
                    following_direction=decision.following_direction,
                )
                if is_submission
                else EvolutionDecision(
                    expected_revision=decision.expected_revision,
                    conditions_basis=decision.conditions_basis,
                    work_basis=decision.work_basis,
                    cause=decision.cause,
                    replacement=expanded_replacement,
                    criteria_review=decision.criteria_review,
                    judgment=decision.judgment,
                    conditions=decision.conditions,
                    arrangements=decision.arrangements,
                    following_direction=decision.following_direction,
                )
            )
            sequence = int(head.current_sequence) + 1
            decision_document = expanded_decision.as_dict()
            decision_hash = canonical_hash(decision_document)
            author_document = author.as_dict()
            author_hash = canonical_hash(author_document)
            cause_hash = canonical_hash(cause)
            revision_ref = evolved_goal_revision_ref(
                quest_ref=quest_ref,
                parent_ref=str(head.current_revision_ref),
                sequence=sequence,
                decision_hash=decision_hash,
                author_hash=author_hash,
            )
            quest_cols = {
                str(r[1])
                for r in connection.execute(text("PRAGMA table_info(rg_quests)")).all()
            }
            if "initial_goal_revision_ref" in quest_cols:
                colliding_init = connection.execute(
                    text(
                        "SELECT quest_ref FROM rg_quests "
                        "WHERE initial_goal_revision_ref=:ref LIMIT 1"
                    ),
                    {"ref": revision_ref},
                ).first()
                if colliding_init is not None:
                    raise InvariantViolation(
                        "invariant.violated",
                        detail_kind="corrupt_ledger",
                        message="Evolved goal revision short ref collides with initial goal revision.",
                    )
            else:
                quest_row = connection.execute(
                    text("SELECT quest_ref, draft_revision, draft_hash FROM rg_quests WHERE quest_ref=:quest_ref"),
                    {"quest_ref": quest_ref},
                ).first()
                if quest_row is not None and revision_ref == initial_goal_revision_ref(quest_row):
                    raise InvariantViolation(
                        "invariant.violated",
                        detail_kind="corrupt_ledger",
                        message="Evolved goal revision short ref collides with initial goal revision.",
                    )
            existing_rev = connection.execute(
                text("SELECT quest_ref, sequence, decision_hash, author_hash FROM rg_quest_goal_revisions WHERE revision_ref=:ref"),
                {"ref": revision_ref},
            ).first()
            if existing_rev is not None:
                raise InvariantViolation(
                    "invariant.violated",
                    detail_kind="corrupt_ledger",
                    message="Evolved goal revision short ref collision detected.",
                )
            receipt_ref = new_ref("rg_goal_receipt")
            receipt = _goal_receipt(
                receipt_ref=receipt_ref,
                revision_ref=revision_ref,
                quest_ref=quest_ref,
                parent_ref=head.current_revision_ref,
                sequence=sequence,
                decision_hash=decision_hash,
                author_hash=author_hash,
                cause_hash=cause_hash,
            )
            now = time.time()
            connection.execute(
                text(
                    "INSERT INTO rg_quest_goal_revisions "
                    "(revision_ref,quest_ref,parent_ref,sequence,decision_json,"
                    "decision_hash,author_json,author_hash,cause_json,cause_hash,"
                    "receipt_ref,receipt_json,receipt_hash,accepted_at) VALUES "
                    "(:revision_ref,:quest_ref,:parent_ref,:sequence,:decision_json,"
                    ":decision_hash,:author_json,:author_hash,:cause_json,:cause_hash,"
                    ":receipt_ref,:receipt_json,:receipt_hash,:accepted_at)"
                ),
                {
                    "revision_ref": revision_ref,
                    "quest_ref": quest_ref,
                    "parent_ref": head.current_revision_ref,
                    "sequence": sequence,
                    "decision_json": canonical_json(decision_document),
                    "decision_hash": decision_hash,
                    "author_json": canonical_json(author_document),
                    "author_hash": author_hash,
                    "cause_json": canonical_json(cause),
                    "cause_hash": cause_hash,
                    "receipt_ref": receipt_ref,
                    "receipt_json": canonical_json(receipt),
                    "receipt_hash": canonical_hash(receipt),
                    "accepted_at": now,
                },
            )
            for condition in conditions:
                connection.execute(
                    text(
                        "INSERT INTO rg_goal_revision_conditions "
                        "(revision_ref,condition_ref,source_json,source_hash,"
                        "source_text,meaning,status,superseding_source_json) "
                        "VALUES (:revision_ref,:condition_ref,:source_json,"
                        ":source_hash,:source_text,:meaning,:status,"
                        ":superseding_source_json)"
                    ),
                    {"revision_ref": revision_ref, **condition},
                )
            for item in expanded_decision.arrangements:
                item_document = item.as_dict()
                intent_ref = _goal_work_intent_ref(revision_ref, item.work.work_ref)
                connection.execute(
                    text(
                        "INSERT INTO rg_goal_work_intents "
                        "(intent_ref,revision_ref,work_ref,decision_kind,work_json,"
                        "work_hash,decision_json,decision_hash,created_at) VALUES "
                        "(:intent_ref,:revision_ref,:work_ref,:decision_kind,"
                        ":work_json,:work_hash,:decision_json,:decision_hash,:created_at)"
                    ),
                    {
                        "intent_ref": intent_ref,
                        "revision_ref": revision_ref,
                        "work_ref": item.work.work_ref,
                        "decision_kind": item.kind,
                        "work_json": canonical_json(item.work.as_dict()),
                        "work_hash": canonical_hash(item.work.as_dict()),
                        "decision_json": canonical_json(item_document),
                        "decision_hash": canonical_hash(item_document),
                        "created_at": now,
                    },
                )
            updated = connection.execute(
                text(
                    "UPDATE rg_quest_goal_heads SET current_revision_ref=:revision_ref,"
                    "current_sequence=:sequence,updated_at=:now WHERE quest_ref=:quest_ref "
                    "AND current_revision_ref=:parent_ref AND current_sequence=:prior "
                    "AND status='open'"
                ),
                {
                    "revision_ref": revision_ref,
                    "sequence": sequence,
                    "now": now,
                    "quest_ref": quest_ref,
                    "parent_ref": head.current_revision_ref,
                    "prior": int(head.current_sequence),
                },
            )
            if updated.rowcount != 1:
                raise OwnerConflict("goal_evolution_basis_stale")
            goal = query_goal_revision_in_transaction(
                connection, quest_ref=quest_ref, revision_ref=revision_ref
            )
            if goal is None:
                raise OwnerConflict("quest_goal_revision_invalid")
            result = {
                "status": "accepted",
                "goal": goal,
                "work": {
                    "basis_ref": current_work["basis_ref"],
                    "intents": [
                        {
                            "intent_ref": _goal_work_intent_ref(
                                revision_ref, item.work.work_ref
                            ),
                            "decision": item.as_dict(),
                            "actual_status": "pending"
                            if item.kind in {"stop", "do_not_start"}
                            else "observed",
                        }
                        for item in expanded_decision.arrangements
                    ],
                },
                "replayed": False,
            }
            connection.execute(
                text(
                    "INSERT INTO rg_goal_evolution_effects "
                    "(effect_key,root_kind,run_ref,operation_ref,effect_id,"
                    "command_json,command_hash,revision_ref,receipt_json,receipt_hash,"
                    "created_at) VALUES (:effect_key,:root_kind,:run_ref,"
                    ":operation_ref,:effect_id,:command_json,:command_hash,"
                    ":revision_ref,:receipt_json,:receipt_hash,:created_at)"
                ),
                {
                    "effect_key": effect_key,
                    "root_kind": author.kind,
                    "run_ref": author.run_ref,
                    "operation_ref": author.operation_ref,
                    "effect_id": effect_id,
                    "command_json": canonical_json(command),
                    "command_hash": canonical_hash(command),
                    "revision_ref": revision_ref,
                    "receipt_json": canonical_json(result),
                    "receipt_hash": canonical_hash(result),
                    "created_at": now,
                },
            )
            connection.execute(
                text(
                    "UPDATE research_graph_state SET revision=revision+1 "
                    "WHERE singleton='owner'"
                )
            )
            self._feed.record(
                connection,
                "research_graph.quest_goal_evolved",
                {
                    "quest_ref": quest_ref,
                    "revision_ref": revision_ref,
                    "sequence": sequence,
                    "cause_kind": cause["kind"],
                },
            )
            return result

    def query_quest_goal_history(
        self, quest_ref: str, *, offset: int = 0, limit: int = 50
    ) -> dict[str, object]:
        with self._database.read_snapshot() as connection:
            return self._query_quest_goal_history_in_transaction(
                connection, quest_ref, offset=offset, limit=limit
            )

    def _query_quest_goal_history_in_transaction(
        self, connection, quest_ref: str, *, offset: int = 0, limit: int = 50
    ) -> dict[str, object]:
        _required_ref(quest_ref, "quest_goal_history_invalid")
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise OwnerConflict("quest_goal_history_invalid")
        quest = connection.execute(
            text("SELECT * FROM rg_quests WHERE quest_ref=:quest_ref"),
            {"quest_ref": quest_ref},
        ).first()
        if quest is None:
            return {"items": [], "total": 0, "offset": offset, "limit": limit, "next_offset": None}
        evolved_count = int(
            connection.execute(
                text(
                    "SELECT COUNT(*) FROM rg_quest_goal_revisions WHERE quest_ref=:quest_ref"
                ),
                {"quest_ref": quest_ref},
            ).scalar_one()
        )
        total = 1 + evolved_count
        items: list[dict[str, object]] = []
        if offset == 0:
            items.append(
                self._quest_goal_revision_detail_in_transaction(
                    connection, initial_goal_binding(quest)
                )
            )
            remaining = limit - 1
            evolved_offset = 0
        else:
            remaining = limit
            evolved_offset = offset - 1
        evolved = connection.execute(
            text(
                "SELECT revision_ref FROM rg_quest_goal_revisions WHERE "
                "quest_ref=:quest_ref ORDER BY sequence LIMIT :limit OFFSET :offset"
            ),
            {
                "quest_ref": quest_ref,
                "limit": remaining + 1,
                "offset": evolved_offset,
            },
        ).all() if offset < total else []
        for row in evolved[:remaining]:
            value = query_goal_revision_in_transaction(
                connection, quest_ref=quest_ref, revision_ref=row.revision_ref
            )
            if value is None:
                raise OwnerConflict("quest_goal_revision_invalid")
            verify_goal_revision_ancestry_in_transaction(connection, value)
            items.append(
                self._quest_goal_revision_detail_in_transaction(
                    connection, value
                )
            )
        next_offset = offset + len(items) if items and offset + len(items) < total else None
        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "next_offset": next_offset,
        }

    def _quest_goal_revision_detail_in_transaction(
        self, connection, binding: dict[str, object]
    ) -> dict[str, object]:
        if binding.get("origin") != "evolution":
            return {**binding, "conditions": None, "conditions_review": None}
        row = connection.execute(
            text(
                "SELECT decision_json FROM rg_quest_goal_revisions "
                "WHERE revision_ref=:revision_ref"
            ),
            {"revision_ref": binding["goal_revision_ref"]},
        ).one()
        review = parse_evolution_decision(
            decoded_object(row.decision_json)
        ).conditions
        runtime = read_runtime_conditions_in_transaction(
            connection,
            str(binding["quest_ref"]),
            revision=str(review["runtime_conditions_ref"]),
        )
        rows = connection.execute(
            text(
                "SELECT * FROM rg_goal_revision_conditions WHERE "
                "revision_ref=:revision_ref ORDER BY condition_ref"
            ),
            {"revision_ref": binding["goal_revision_ref"]},
        ).all()
        return {
            **binding,
            "conditions": {
                "runtime_conditions": runtime,
                "enduring": [_condition_public(condition) for condition in rows],
            },
            "conditions_review": review,
        }

    def query_quest_goal_view(
        self,
        quest_ref: str,
        *,
        direction_cut: dict[str, object] | None = None,
        author: ResearchRoot | None = None,
        history_offset: int = 0,
        history_limit: int = 20,
        intents_offset: int = 0,
        intents_limit: int | None = None,
    ) -> dict[str, object]:
        if type(intents_offset) is not int or intents_offset < 0:
            raise OwnerConflict("quest_goal_history_invalid")
        if intents_limit is not None and (type(intents_limit) is not int or not 1 <= intents_limit <= 25):
            raise OwnerConflict("quest_goal_history_invalid")
        with self._database.read_snapshot() as connection:
            current = query_goal_revision_in_transaction(connection, quest_ref=quest_ref)
            if current is None:
                raise OwnerConflict("quest_goal_revision_not_found")
            verify_goal_revision_ancestry_in_transaction(connection, current)
            current_revision_ref = str(current["goal_revision_ref"])
            conditions = self._quest_goal_conditions_in_transaction(
                connection,
                quest_ref=quest_ref,
                revision_ref=current_revision_ref,
            )
            intent_rows = connection.execute(
                text(
                    "SELECT i.* FROM rg_goal_work_intents i JOIN "
                    "rg_quest_goal_revisions r ON r.revision_ref=i.revision_ref "
                    "WHERE r.quest_ref=:quest_ref ORDER BY r.sequence,i.work_ref"
                ),
                {"quest_ref": quest_ref},
            ).all()
            intents_total = len(intent_rows)
            if intents_limit is None:
                selected_intent_rows = intent_rows
                intents_next_offset = None
            else:
                selected_intent_rows = intent_rows[intents_offset : intents_offset + intents_limit]
                intents_next_offset = (
                    intents_offset + len(selected_intent_rows)
                    if selected_intent_rows and intents_offset + len(selected_intent_rows) < intents_total
                    else None
                )
            intents = [
                self._quest_goal_work_intent_view(
                    connection, row, current_revision_ref=current_revision_ref
                )
                for row in selected_intent_rows
            ]
            alignment = self._quest_goal_alignment_in_transaction(
                connection, quest_ref=quest_ref, current_ref=current_revision_ref
            )
            history = self._query_quest_goal_history_in_transaction(
                connection, quest_ref, offset=history_offset, limit=history_limit
            )
            live_work_items = (
                self._quest_goal_work_in_transaction(
                    connection, quest_ref=quest_ref, author=author
                )
                if author is not None
                else None
            )
            cut_diff: dict[str, object] | None = None
            if isinstance(direction_cut, dict):
                frozen_goal = direction_cut.get("goal")
                frozen_conditions = direction_cut.get("conditions")
                frozen_work = direction_cut.get("work")
                changed_fields: list[str] = []
                if isinstance(frozen_goal, dict):
                    fg_doc = frozen_goal.get("goal") if isinstance(frozen_goal.get("goal"), dict) else {}
                    cg_doc = current.get("goal") if isinstance(current.get("goal"), dict) else {}
                    if fg_doc.get("goal") != cg_doc.get("goal"):
                        changed_fields.append("goal")
                    if fg_doc.get("completion_criteria") != cg_doc.get("completion_criteria"):
                        changed_fields.append("completion_criteria")
                    fg_bg = _normalize_background(
                        frozen_goal.get("background")
                        if "background" in frozen_goal
                        else fg_doc.get("background_and_initial_direction", fg_doc.get("background"))
                    )
                    cg_bg = _normalize_background(current.get("background"))
                    if fg_bg != cg_bg:
                        changed_fields.append("background")
                goal_changed = bool(changed_fields) or (
                    isinstance(frozen_goal, dict)
                    and frozen_goal.get("goal_revision_ref") != current_revision_ref
                )
                conditions_changed = (
                    frozen_conditions != conditions
                    if isinstance(frozen_conditions, dict)
                    else False
                )
                work_changed = False
                if live_work_items is not None and isinstance(frozen_work, dict):
                    live_work = work_basis(live_work_items)
                    work_changed = frozen_work != live_work
                cut_diff = {
                    "goal_changed": goal_changed,
                    "conditions_changed": conditions_changed,
                    "work_changed": work_changed,
                    "changed_fields": changed_fields,
                    "frozen_goal": frozen_goal if isinstance(frozen_goal, dict) else None,
                }
        work_block: dict[str, object] = {"intents": intents}
        if intents_limit is not None:
            work_block.update(
                {
                    "intents_total": intents_total,
                    "intents_offset": intents_offset,
                    "intents_limit": intents_limit,
                    "intents_next_offset": intents_next_offset,
                }
            )
        view: dict[str, object] = {
            "status": "ready",
            "current": current,
            "operation_basis": direction_cut,
            "conditions": conditions,
            "work": work_block,
            "guidance_alignment": alignment,
            "history": history,
        }
        if live_work_items is not None:
            view["_live_work"] = [item.as_dict() for item in live_work_items]
        if cut_diff is not None:
            view["_direction_cut_diff"] = cut_diff
        return view

    def next_unfulfilled_goal_work_intent(self) -> dict[str, object] | None:
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    "SELECT i.* FROM rg_goal_work_intents i JOIN "
                    "rg_quest_goal_revisions r ON r.revision_ref=i.revision_ref "
                    "JOIN rg_quest_goal_heads h ON h.quest_ref=r.quest_ref AND "
                    "h.current_revision_ref=i.revision_ref WHERE i.decision_kind "
                    "IN ('stop','do_not_start') ORDER BY i.created_at,i.intent_ref"
                )
            ).all()
            for row in rows:
                decision = decoded_object(row.decision_json)
                if canonical_hash(decision) != row.decision_hash:
                    raise OwnerConflict("goal_work_intent_invalid")
                target_ref = decision["work"]["target_ref"]
                if row.decision_kind == "stop":
                    lifecycle = connection.execute(
                        text(
                            "SELECT status,cancel_goal_intent_ref FROM "
                            "ar_target_root_lifecycles WHERE target_ref=:target_ref"
                        ),
                        {"target_ref": target_ref},
                    ).first()
                    if (
                        lifecycle is not None
                        and lifecycle.status == "running"
                        and lifecycle.cancel_goal_intent_ref is None
                    ):
                        return {
                            "intent_ref": row.intent_ref,
                            "decision_kind": row.decision_kind,
                        }
                else:
                    block = connection.execute(
                        text(
                            "SELECT 1 FROM ar_target_goal_admission_blocks WHERE "
                            "target_ref=:target_ref "
                            "UNION SELECT 1 FROM ar_target_work_notices WHERE "
                            "target_ref=:target_ref"
                        ),
                        {"target_ref": target_ref},
                    ).first()
                    activation = connection.execute(
                        text(
                            "SELECT 1 WHERE "
                            "EXISTS (SELECT 1 FROM ar_target_run_activations WHERE "
                            "target_ref=:target_ref) OR "
                            "EXISTS (SELECT 1 FROM ar_target_root_lifecycles WHERE "
                            "target_ref=:target_ref)"
                        ),
                        {"target_ref": target_ref},
                    ).first()
                    if block is None and activation is None:
                        return {
                            "intent_ref": row.intent_ref,
                            "decision_kind": row.decision_kind,
                        }
        return None

    def _quest_goal_conditions_in_transaction(
        self, connection, *, quest_ref: str, revision_ref: str
    ) -> dict[str, object]:
        runtime = read_runtime_conditions_in_transaction(connection, quest_ref)
        rows = connection.execute(
            text(
                "SELECT * FROM rg_goal_revision_conditions WHERE "
                "revision_ref=:revision_ref AND status='active' "
                "ORDER BY condition_ref"
            ),
            {"revision_ref": revision_ref},
        ).all()
        clauses = [_condition_public(row) for row in rows]
        core = {"runtime_conditions": runtime, "enduring": clauses}
        return {**core, "basis_ref": deterministic_short_ref("goal_conditions", core)}

    def _quest_goal_work_in_transaction(
        self, connection, *, quest_ref: str, author: ResearchRoot
    ) -> tuple[WorkHandle, ...]:
        items: list[WorkHandle] = []
        if author.kind != "target":
            stage = connection.execute(
                text(
                    "SELECT r.*,a.generation FROM ar_stage_runs r JOIN "
                    "ae_stage_run_requests q ON q.request_ref=r.request_ref JOIN "
                    "ar_stage_attempts a ON a.attempt_ref=r.current_attempt_ref "
                    "WHERE r.run_ref=:run_ref AND q.quest_ref=:quest_ref "
                    "AND r.stage=:stage"
                ),
                {"run_ref": author.run_ref, "quest_ref": quest_ref, "stage": author.kind},
            ).first()
            if stage is None:
                raise OwnerConflict("goal_author_work_unbound")
            items.append(
                WorkHandle(
                    work_ref="stage:" + stage.run_ref,
                    kind="stage",
                    cycle_ref=stage.cycle_ref,
                    run_ref=stage.run_ref,
                    attempt_ref=stage.current_attempt_ref,
                    lifecycle_generation=int(stage.generation),
                    state_revision=int(stage.epoch),
                    frozen_contract_ref=stage.context_pack_hash,
                    state=stage.status,
                )
            )
        target_rows = connection.execute(
            text(
                "SELECT t.target_ref,t.spec_hash,g.cycle_ref,l.target_run_ref,"
                "f.state_revision,f.state AS frontier_state,lc.status AS lifecycle_status,"
                "lc.target_attempt_ref,lc.cancel_ref,"
                "COALESCE("
                "(SELECT MAX(h.ordinal) FROM ar_target_root_handle_history h WHERE "
                "h.target_ref=t.target_ref AND h.target_run_ref=l.target_run_ref),"
                "(SELECT MAX(h.ordinal) FROM ar_target_run_handles h WHERE "
                "h.target_ref=t.target_ref)"
                ") AS generation,"
                "(SELECT w.workspace_ref FROM ar_target_run_workspaces w WHERE "
                "w.target_ref=t.target_ref AND w.status='active' ORDER BY w.ordinal "
                "DESC LIMIT 1) AS workspace_ref,"
                "b.intent_ref AS block_intent_ref "
                "FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref "
                "LEFT JOIN ar_target_launches l ON l.target_ref=t.target_ref "
                "LEFT JOIN ar_target_frontier_entries f ON f.target_ref=t.target_ref "
                "LEFT JOIN ar_target_root_lifecycles lc ON lc.target_ref=t.target_ref "
                "LEFT JOIN ar_target_goal_admission_blocks b ON b.target_ref=t.target_ref "
                "WHERE g.quest_ref=:quest_ref AND NOT EXISTS "
                "(SELECT 1 FROM rg_target_commits c WHERE c.target_ref=t.target_ref) "
                "AND NOT EXISTS "
                "(SELECT 1 FROM ar_target_work_notices n WHERE n.target_ref=t.target_ref) "
                "ORDER BY t.ordinal,t.target_ref"
            ),
            {"quest_ref": quest_ref},
        ).all()
        for row in target_rows:
            if row.block_intent_ref is not None:
                continue
            if row.lifecycle_status in {"completed", "cancelled", "failed", "finalizing"}:
                continue
            state = (
                "cancel_pending"
                if row.lifecycle_status == "running" and row.cancel_ref is not None
                else "running"
                if row.lifecycle_status == "running"
                else "queued"
            )
            items.append(
                WorkHandle(
                    work_ref="target:" + row.target_ref,
                    kind="target",
                    cycle_ref=row.cycle_ref,
                    run_ref=row.target_run_ref,
                    attempt_ref=row.target_attempt_ref,
                    lifecycle_generation=None if row.generation is None else int(row.generation),
                    state_revision=0 if row.state_revision is None else int(row.state_revision),
                    frozen_contract_ref=row.spec_hash,
                    state=state,
                    target_ref=row.target_ref,
                    workspace_ref=row.workspace_ref,
                )
            )
        if author.kind == "target" and not any(
            item.kind == "target" and item.run_ref == author.run_ref for item in items
        ):
            raise OwnerConflict("goal_author_work_unbound")
        return tuple(items)

    def _resolve_submission_arrangements(
        self,
        connection,
        *,
        parent_ref: str,
        live_handles: tuple[WorkHandle, ...],
        handles: dict[str, WorkHandle],
        submissions: tuple[object, ...],
    ) -> list[WorkDecision]:
        named = {item.work_ref: item for item in submissions}
        if not set(named) <= set(handles):
            raise OwnerConflict("goal_work_coverage_invalid")
        prior_rows = connection.execute(
            text(
                "SELECT work_ref, decision_json, decision_hash "
                "FROM rg_goal_work_intents WHERE revision_ref=:revision_ref"
            ),
            {"revision_ref": parent_ref},
        ).all()
        prior_intents: dict[str, dict[str, object]] = {}
        for row in prior_rows:
            prior_decision = decoded_object(row.decision_json)
            if canonical_hash(prior_decision) != row.decision_hash:
                raise OwnerConflict("goal_work_intent_invalid")
            prior_intents[str(row.work_ref)] = prior_decision
        resolved: list[WorkDecision] = []
        for handle in live_handles:
            sub = named.get(handle.work_ref)
            if sub is not None:
                resolved.append(
                    WorkDecision(
                        kind=sub.kind,
                        work=handle,
                        reason=sub.reason,
                        retention=sub.retention,
                    )
                )
                continue
            prior = prior_intents.get(handle.work_ref)
            if prior is not None and (
                (
                    prior.get("kind") == "stop"
                    and handle.kind == "target"
                    and handle.state in {"running", "cancel_pending"}
                )
                or (
                    prior.get("kind") == "do_not_start"
                    and handle.kind == "target"
                    and handle.state == "queued"
                )
            ):
                resolved.append(
                    WorkDecision(
                        kind=prior["kind"],
                        work=handle,
                        reason=str(prior["reason"]),
                        retention=prior.get("retention"),
                    )
                )
            else:
                resolved.append(
                    WorkDecision(
                        kind="continue",
                        work=handle,
                        reason="Unchanged active work continues under its frozen contract.",
                    )
                )
        return resolved

    def _expand_goal_arrangements_retention(
        self,
        decisions: list[WorkDecision],
        *,
        preverified_assets: dict[str, tuple[object | None, OwnerConflict | None]],
    ) -> tuple[WorkDecision, ...]:
        expanded: list[WorkDecision] = []
        for item in decisions:
            if item.kind != "stop" or item.retention is None:
                expanded.append(item)
                continue
            retention = dict(item.retention)
            if retention["kind"] in {"pending", "inspected_none"}:
                if retention.get("workspace_ref") is None:
                    if item.work.workspace_ref is None:
                        raise OwnerConflict("goal_retention_workspace_invalid")
                    retention["workspace_ref"] = item.work.workspace_ref
                expanded.append(
                    WorkDecision(
                        kind=item.kind,
                        work=item.work,
                        reason=item.reason,
                        retention=retention,
                    )
                )
                continue
            memory = getattr(self, "_quest_goal_research_memory", None)
            target_run_agent = getattr(self, "_quest_goal_target_run_agent", None)
            if memory is None or target_run_agent is None:
                raise OwnerConflict("goal_retention_verifier_unavailable")
            expanded_assets = []
            for asset in retention["assets"]:
                if "asset_ref" in asset:
                    expanded_assets.append(dict(asset))
                    continue
                version_ref = str(asset["version_ref"])
                if version_ref in preverified_assets:
                    accepted, verify_error = preverified_assets[version_ref]
                else:
                    accepted = memory.query_asset_version(version_ref)
                    verify_error = None
                if accepted is None or verify_error is not None:
                    raise OwnerConflict("goal_retained_asset_invalid")
                expanded_assets.append(
                    {
                        "asset_ref": accepted.asset_ref,
                        "version_ref": accepted.version_ref,
                        "content_hash": accepted.content_hash,
                        "manifest_hash": accepted.manifest_hash,
                        "receipt": accepted.receipt.as_public_dict(),
                        "meaning": asset["meaning"],
                    }
                )
            expanded.append(
                WorkDecision(
                    kind=item.kind,
                    work=item.work,
                    reason=item.reason,
                    retention={"kind": "selected", "assets": expanded_assets},
                )
            )
        return tuple(expanded)

    def _verify_goal_cause_in_transaction(
        self,
        connection,
        *,
        quest_ref: str,
        author: ResearchRoot,
        direction_cut: dict[str, object],
        cause: dict[str, object],
    ) -> dict[str, object]:
        if cause["kind"] == "human_guidance":
            delivery = _verified_guidance_delivery(
                connection,
                quest_ref=quest_ref,
                author=author,
                delivery_ref=str(cause["delivery_ref"]),
                expected_guide=cause.get("guide_ref"),
            )
            binding = direction_cut.get("guidance_binding")
            if binding is not None and binding != delivery["binding"]:
                raise OwnerConflict("goal_guidance_cause_unbound")
            scope = delivery.get("semantic_scope")
            if scope is not None and scope.get("kind") != "quest":
                raise OwnerConflict("guidance_goal_scope_confirmation_required")
            return {
                "kind": "human_guidance",
                "delivery_ref": str(cause["delivery_ref"]),
                "guide_ref": delivery["guide_ref"],
            }
        evidence = cause.get("evidence")
        assert isinstance(evidence, list)
        expanded_evidence = []
        for item in evidence:
            if "source_ref" in item:
                row = connection.execute(
                    text(
                        "SELECT v.version_ref, v.asset_ref FROM rm_asset_versions v JOIN rg_asset_roles r "
                        "ON r.version_ref=v.version_ref WHERE r.quest_ref=:quest_ref AND "
                        "v.version_ref=:version_ref AND (v.asset_ref=:source_ref OR "
                        "v.version_ref=:source_ref)"
                    ),
                    {"quest_ref": quest_ref, **item},
                ).first()
                if row is None:
                    raise OwnerConflict("goal_evidence_cause_unbound")
                expanded_evidence.append(dict(item))
            else:
                row = connection.execute(
                    text(
                        "SELECT v.version_ref, v.asset_ref FROM rm_asset_versions v JOIN rg_asset_roles r "
                        "ON r.version_ref=v.version_ref WHERE r.quest_ref=:quest_ref AND "
                        "v.version_ref=:version_ref"
                    ),
                    {"quest_ref": quest_ref, "version_ref": item["version_ref"]},
                ).first()
                if row is None:
                    raise OwnerConflict("goal_evidence_cause_unbound")
                expanded_evidence.append(
                    {"source_ref": row.asset_ref, "version_ref": row.version_ref}
                )
        return {"kind": "evidence", "evidence": expanded_evidence}

    def _verify_goal_conditions_in_transaction(
        self,
        connection,
        *,
        quest_ref: str,
        author: ResearchRoot,
        parent_ref: str,
        cause: dict[str, object],
        conditions: dict[str, object],
        current_conditions: dict[str, object] | None = None,
    ) -> tuple[tuple[dict[str, object], ...], dict[str, object]]:
        prior = connection.execute(
            text(
                "SELECT * FROM rg_goal_revision_conditions WHERE "
                "revision_ref=:revision_ref AND status='active' ORDER BY condition_ref"
            ),
            {"revision_ref": parent_ref},
        ).all()
        prior_refs = {row.condition_ref for row in prior}
        assessments = {
            item["condition_ref"]: item for item in conditions["assessments"]
        }
        if not set(assessments) <= prior_refs:
            raise OwnerConflict("goal_conditions_coverage_invalid")
        result: list[dict[str, object]] = []
        for row in prior:
            assessment = assessments.get(row.condition_ref)
            if assessment is None or assessment["disposition"] == "preserved":
                result.append(
                    {
                        "condition_ref": row.condition_ref,
                        "source_json": row.source_json,
                        "source_hash": row.source_hash,
                        "source_text": row.source_text,
                        "meaning": row.meaning,
                        "status": "active",
                        "superseding_source_json": None,
                    }
                )
                continue
            delivery_ref = assessment["superseding_delivery_ref"]
            if cause.get("kind") != "human_guidance" or cause.get("delivery_ref") != delivery_ref:
                raise OwnerConflict("goal_condition_supersession_invalid")
            source = decoded_object(row.source_json)
            old_guide_ref = source.get("guide_ref")
            newer = _guidance_delivery_source(connection, delivery_ref)
            newer_guide_ref = newer["guide_ref"]
            if not isinstance(old_guide_ref, dict) or newer_guide_ref == old_guide_ref:
                raise OwnerConflict("goal_condition_supersession_invalid")
            if newer_guide_ref["constraint_ref"] == old_guide_ref.get("constraint_ref"):
                if int(newer_guide_ref["revision"]) <= int(old_guide_ref.get("revision", 0)):
                    raise OwnerConflict("goal_condition_supersession_invalid")
            else:
                old_constraint = connection.execute(
                    text(
                        "SELECT created_at FROM hc_soft_constraints "
                        "WHERE constraint_ref=:constraint_ref"
                    ),
                    {"constraint_ref": old_guide_ref.get("constraint_ref")},
                ).first()
                if (
                    old_constraint is None
                    or float(newer["constraint_created_at"]) <= float(old_constraint.created_at)
                ):
                    raise OwnerConflict("goal_condition_supersession_invalid")
            result.append(
                {
                    "condition_ref": row.condition_ref,
                    "source_json": row.source_json,
                    "source_hash": row.source_hash,
                    "source_text": row.source_text,
                    "meaning": row.meaning,
                    "status": "human_superseded",
                    "superseding_source_json": canonical_json(
                        {
                            "kind": "human_guidance",
                            "delivery_ref": delivery_ref,
                            "guide_ref": newer["guide_ref"],
                            "guidance_binding": newer["binding"],
                            "original_text": newer["original_text"],
                            "created_at": newer["created_at"],
                        }
                    ),
                }
            )
        for clause in conditions["newly_identified"]:
            source = _guidance_delivery_source(connection, clause["delivery_ref"])
            if (source["quest_ref"] != quest_ref or source["binding"]["identity"] != {
                    "root_kind": author.kind, "run_ref": author.run_ref,
                    "operation_ref": author.operation_ref}):
                raise OwnerConflict("goal_condition_source_invalid")
            scope = source.get("semantic_scope")
            if scope is not None and scope.get("kind") != "quest":
                raise OwnerConflict("guidance_goal_scope_confirmation_required")
            original = source["original_text"]
            if "start" in clause and "end" in clause:
                start, end = int(clause["start"]), int(clause["end"])
                if end > len(original) or original[start:end] != clause["text"]:
                    raise OwnerConflict("goal_condition_source_invalid")
            else:
                needle = clause["text"]
                first_idx = original.find(needle)
                if first_idx < 0 or original.find(needle, first_idx + 1) >= 0:
                    raise OwnerConflict("goal_condition_source_invalid")
                start, end = first_idx, first_idx + len(needle)
            condition_identity = {
                "kind": "human_guidance",
                "guide_ref": source["guide_ref"],
                "start": start,
                "end": end,
            }
            condition_ref = deterministic_short_ref("goal_condition", condition_identity)
            if condition_ref in {item["condition_ref"] for item in result}:
                raise OwnerConflict("goal_condition_duplicate")
            source_document = {
                "kind": "human_guidance",
                "delivery_ref": clause["delivery_ref"],
                "guide_ref": source["guide_ref"],
                "start": start,
                "end": end,
                "created_at": source["created_at"],
            }
            result.append(
                {
                    "condition_ref": condition_ref,
                    "source_json": canonical_json(source_document),
                    "source_hash": canonical_hash(source_document),
                    "source_text": clause["text"],
                    "meaning": clause["meaning"],
                    "status": "active",
                    "superseding_source_json": None,
                }
            )
        expanded_assessments = list(conditions["assessments"]) + [
            {
                "condition_ref": row.condition_ref,
                "disposition": "preserved",
                "explanation": "Unchanged active enduring condition preserved.",
            }
            for row in prior
            if row.condition_ref not in assessments
        ]
        runtime_conditions_ref = conditions.get("runtime_conditions_ref")
        if runtime_conditions_ref is None and current_conditions is not None:
            runtime_conditions_ref = str(
                current_conditions["runtime_conditions"]["revision"]
            )
        expanded_conditions_review = {
            "runtime_conditions_ref": runtime_conditions_ref,
            "assessments": expanded_assessments,
            "newly_identified": conditions["newly_identified"],
        }
        return tuple(result), expanded_conditions_review

    def _verify_goal_retention_in_transaction(
        self,
        connection,
        *,
        quest_ref: str,
        decisions: tuple[WorkDecision, ...],
        preverified_assets: dict[str, tuple[object | None, OwnerConflict | None]] | None = None,
    ) -> None:
        for item in decisions:
            if item.kind != "stop":
                continue
            retention = item.retention
            assert retention is not None
            if retention["kind"] in {"pending", "inspected_none"}:
                if (
                    item.work.workspace_ref is None
                    or retention["workspace_ref"] != item.work.workspace_ref
                ):
                    raise OwnerConflict("goal_retention_workspace_invalid")
                continue
            memory = getattr(self, "_quest_goal_research_memory", None)
            target_run_agent = getattr(self, "_quest_goal_target_run_agent", None)
            if memory is None or target_run_agent is None:
                raise OwnerConflict("goal_retention_verifier_unavailable")
            workspace_row = connection.execute(
                text(
                    "SELECT 1 FROM ar_target_run_workspaces WHERE workspace_ref = :workspace_ref "
                    "AND target_ref = :target_ref AND target_run_ref = :target_run_ref LIMIT 1"
                ),
                {
                    "workspace_ref": item.work.workspace_ref,
                    "target_ref": item.work.target_ref,
                    "target_run_ref": item.work.run_ref,
                },
            ).first()
            if workspace_row is None:
                raise OwnerConflict("goal_retention_workspace_invalid")
            for asset in retention["assets"]:
                row = connection.execute(
                    text(
                        "SELECT v.*,c.custody_mode FROM rm_asset_versions v JOIN "
                        "rm_asset_custodies c ON c.version_ref=v.version_ref JOIN "
                        "rg_asset_roles r ON r.version_ref=v.version_ref AND "
                        "r.quest_ref=:quest_ref WHERE v.version_ref=:version_ref "
                        "AND v.asset_ref=:asset_ref AND c.custody_mode='managed'"
                    ),
                    {
                        "quest_ref": quest_ref,
                        "version_ref": asset["version_ref"],
                        "asset_ref": asset["asset_ref"],
                    },
                ).first()
                if (
                    row is None
                    or row.content_hash != asset["content_hash"]
                    or row.manifest_hash != asset["manifest_hash"]
                    or row.receipt_ref != asset["receipt"]["receipt_ref"]
                    or row.receipt_hash != asset["receipt"]["payload_hash"]
                ):
                    raise OwnerConflict("goal_retained_asset_invalid")
                provenance = decoded_object(row.provenance_json)
                if canonical_hash(provenance) != row.provenance_hash:
                    raise OwnerConflict("goal_retained_asset_producer_invalid")
                if (
                    provenance.get("schema_ref") == "meta-research/target-workspace-note/v1"
                    or provenance.get("producer_kind") == "target_workspace"
                ):
                    if (
                        provenance.get("schema_ref") != "meta-research/target-workspace-note/v1"
                        or provenance.get("target_ref") != item.work.target_ref
                        or provenance.get("target_run_ref") != item.work.run_ref
                        or provenance.get("workspace_ref") != item.work.workspace_ref
                        or provenance.get("source_content_hash") != row.content_hash
                        or provenance.get("producer_kind") != "target_workspace"
                    ):
                        raise OwnerConflict("goal_retained_asset_producer_invalid")
                elif provenance.get("kind") == "workspace_selection":
                    source = provenance.get("source")
                    source_work = provenance.get("source_work")
                    if (
                        not isinstance(source, dict)
                        or not isinstance(source_work, dict)
                        or source.get("workspace_ref") != item.work.workspace_ref
                        or source_work.get("workspace_ref") != item.work.workspace_ref
                        or source_work.get("target_ref") != item.work.target_ref
                        or source_work.get("work_ref") != item.work.run_ref
                    ):
                        raise OwnerConflict("goal_retained_asset_producer_invalid")
                else:
                    raise OwnerConflict("goal_retained_asset_producer_invalid")
                if preverified_assets is not None and asset["version_ref"] in preverified_assets:
                    accepted, verify_error = preverified_assets[asset["version_ref"]]
                else:
                    accepted = memory.query_asset_version(asset["version_ref"])
                    verify_error = None
                if (
                    accepted is None
                    or accepted.asset_ref != asset["asset_ref"]
                    or accepted.content_hash != asset["content_hash"]
                    or accepted.manifest_hash != asset["manifest_hash"]
                    or accepted.receipt.as_public_dict() != asset["receipt"]
                    or "managed" not in accepted.custody_modes
                    or verify_error is not None
                ):
                    raise OwnerConflict("goal_retained_asset_invalid")

    def _quest_goal_work_intent_view(
        self, connection, row, *, current_revision_ref: str | None = None
    ) -> dict[str, object]:
        decision = decoded_object(row.decision_json)
        if canonical_hash(decision) != row.decision_hash:
            raise OwnerConflict("goal_work_intent_invalid")
        actual = "observed"
        source_intent_ref = None
        if row.decision_kind == "stop":
            lifecycle = connection.execute(
                text(
                    "SELECT status,cancel_ref,cancel_goal_intent_ref,target_run_ref,"
                    "target_attempt_ref FROM "
                    "ar_target_root_lifecycles WHERE target_ref=:target_ref"
                ),
                {"target_ref": decision["work"]["target_ref"]},
            ).first()
            generation = connection.execute(
                text(
                    "SELECT COALESCE("
                    "(SELECT MAX(ordinal) FROM ar_target_root_handle_history WHERE "
                    "target_ref=:target_ref AND target_run_ref=:target_run_ref),"
                    "(SELECT MAX(ordinal) FROM ar_target_run_handles WHERE "
                    "target_ref=:target_ref)"
                    ")"
                ),
                {
                    "target_ref": decision["work"]["target_ref"],
                    "target_run_ref": decision["work"]["run_ref"],
                },
            ).scalar_one()
            attempt_matched = False
            if lifecycle is not None:
                if lifecycle.target_attempt_ref == decision["work"]["attempt_ref"]:
                    attempt_matched = True
                else:
                    attempt_matched = (
                        connection.execute(
                            text(
                                "SELECT 1 FROM ar_target_root_handle_history WHERE "
                                "target_ref=:target_ref AND target_run_ref=:target_run_ref "
                                "AND execution_attempt_ref=:attempt_ref"
                            ),
                            {
                                "target_ref": decision["work"]["target_ref"],
                                "target_run_ref": decision["work"]["run_ref"],
                                "attempt_ref": decision["work"]["attempt_ref"],
                            },
                        ).first()
                        is not None
                    )
            work_gen = decision["work"].get("lifecycle_generation")
            exact = lifecycle is not None and (
                lifecycle.target_run_ref == decision["work"]["run_ref"]
                and (
                    lifecycle.cancel_goal_intent_ref == row.intent_ref
                    or (
                        attempt_matched
                        and generation is not None
                        and work_gen is not None
                        and int(generation) >= int(work_gen)
                    )
                )
            )
            if not exact:
                actual = "obsolete"
            elif lifecycle.cancel_ref is not None:
                source_intent_ref = lifecycle.cancel_goal_intent_ref
                if source_intent_ref != row.intent_ref:
                    actual = "superseded"
                else:
                    actual = (
                        lifecycle.status
                        if lifecycle.status in {"cancelled", "failed"}
                        else "cancel_pending"
                    )
            elif current_revision_ref is not None and row.revision_ref != current_revision_ref:
                actual = "superseded"
            elif lifecycle.status == "running":
                actual = "pending"
            elif lifecycle.status == "finalizing":
                actual = "finalizing"
            elif lifecycle.status == "completed":
                actual = "completed"
            else:
                actual = lifecycle.status
        elif row.decision_kind == "do_not_start":
            target_ref = decision["work"]["target_ref"]
            block = connection.execute(
                text(
                    "SELECT intent_ref FROM ar_target_goal_admission_blocks "
                    "WHERE target_ref=:target_ref"
                ),
                {"target_ref": target_ref},
            ).first()
            if block is not None:
                actual = "blocked" if block.intent_ref == row.intent_ref else "superseded"
            else:
                notice = connection.execute(
                    text(
                        "SELECT kind FROM ar_target_work_notices WHERE "
                        "target_ref=:target_ref LIMIT 1"
                    ),
                    {"target_ref": target_ref},
                ).first()
                started = connection.execute(
                    text(
                        "SELECT 1 WHERE "
                        "EXISTS (SELECT 1 FROM ar_target_root_lifecycles WHERE "
                        "target_ref=:target_ref) OR "
                        "EXISTS (SELECT 1 FROM ar_target_run_activations WHERE "
                        "target_ref=:target_ref) OR "
                        "EXISTS (SELECT 1 FROM rg_target_commits WHERE "
                        "target_ref=:target_ref)"
                    ),
                    {"target_ref": target_ref},
                ).first()
                if notice is not None and str(notice.kind) == "goal_cancelled":
                    actual = "blocked"
                elif started is not None or notice is not None:
                    actual = "obsolete"
                elif current_revision_ref is not None and row.revision_ref != current_revision_ref:
                    actual = "superseded"
                else:
                    actual = "pending"
        result = {
            "intent_ref": row.intent_ref,
            "revision_ref": row.revision_ref,
            "decision": decision,
            "actual_status": actual,
        }
        if row.decision_kind == "stop" and source_intent_ref is not None:
            result["source_intent_ref"] = source_intent_ref
        return result

    def _quest_goal_alignment_in_transaction(
        self, connection, *, quest_ref: str, current_ref: str
    ) -> list[dict[str, object]]:
        guides = connection.execute(
            text(
                "SELECT constraint_ref,revision,guidance_hash,receipt_ref,receipt_hash,guidance_json "
                "FROM hc_soft_constraints WHERE scope_ref=:scope_ref AND status='active' "
                "ORDER BY constraint_ref,revision"
            ),
            {"scope_ref": "quest:" + quest_ref},
        ).all()
        ancestry: set[str] = set()
        cursor = current_ref
        while cursor:
            ancestry.add(cursor)
            row = connection.execute(
                text(
                    "SELECT parent_ref FROM rg_quest_goal_revisions WHERE "
                    "revision_ref=:revision_ref"
                ),
                {"revision_ref": cursor},
            ).first()
            cursor = "" if row is None else row.parent_ref
        values = []
        for guide in guides:
            guidance = decoded_object(guide.guidance_json)
            scope = guidance.get("semantic_scope")
            if scope is not None and scope.get("kind") != "quest":
                continue
            if scope is None and guidance.get("strength", 3) != 5:
                continue
            guide_ref = {
                "constraint_ref": guide.constraint_ref,
                "revision": int(guide.revision),
                "guidance_hash": guide.guidance_hash,
                "receipt_ref": guide.receipt_ref,
                "receipt_hash": guide.receipt_hash,
            }
            rows = connection.execute(
                text(
                    "SELECT revision_ref,cause_json,author_json FROM "
                    "rg_quest_goal_revisions WHERE quest_ref=:quest_ref ORDER BY sequence"
                ),
                {"quest_ref": quest_ref},
            ).all()
            match = next(
                (
                    row
                    for row in rows
                    if row.revision_ref in ancestry
                    and decoded_object(row.cause_json).get("guide_ref") == guide_ref
                ),
                None,
            )
            from meta_research.owners.human_guidance import current_guidance_assessments
            treatments = current_guidance_assessments(connection, constraint_ref=guide.constraint_ref,
                revision=guide.revision, guidance_hash=guide.guidance_hash)
            impacts = [item.get("goal_impact", "undetermined") for item in treatments]
            if match is None and "none" in impacts and not any(
                    impact in {"requires_evolution", "undetermined"} for impact in impacts):
                continue
            values.append(
                {
                    "guide_ref": guide_ref,
                    "status": "pending" if match is None else "aligned",
                    "reason": ("awaiting_goal_impact_assessment" if scope is not None
                        and (not impacts or "undetermined" in impacts) and "requires_evolution" not in impacts
                        else "awaiting_goal_evolution") if match is None else None,
                    "scope_confirmation": "legacy_unconfirmed" if scope is None else "confirmed",
                    "aligned_revision": None if match is None else match.revision_ref,
                    "current_revision": current_ref,
                    "authored_by": None if match is None else decoded_object(match.author_json),
                }
            )
        return values


def _condition_public(row) -> dict[str, object]:
    source = decoded_object(row.source_json)
    if canonical_hash(source) != row.source_hash:
        raise OwnerConflict("goal_condition_invalid")
    value = {
        "condition_ref": row.condition_ref,
        "source": source,
        "source_text": row.source_text,
        "meaning": row.meaning,
        "status": row.status,
    }
    if row.superseding_source_json is not None:
        value["superseding_source"] = decoded_object(row.superseding_source_json)
    return value


def _goal_effect_key(*, quest_ref: str, run_ref: str, effect_id: str) -> str:
    return "goal_evolution_effect_" + canonical_hash(
        {
            "quest_ref": quest_ref,
            "run_ref": run_ref,
            "effect_id": effect_id,
        }
    )[:64]


def _goal_effect_replay(connection, effect_key: str, command: dict[str, object]):
    row = connection.execute(
        text("SELECT * FROM rg_goal_evolution_effects WHERE effect_key=:effect_key"),
        {"effect_key": effect_key},
    ).first()
    if row is None:
        return None
    try:
        stored_command = decoded_object(row.command_json)
        receipt = decoded_object(row.receipt_json)
    except (TypeError, ValueError) as error:
        from meta_research.errors import InvariantViolation

        raise InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            message="Stored goal evolution command/receipt JSON is invalid.",
        ) from error
    if (
        canonical_hash(stored_command) != row.command_hash
        or canonical_hash(receipt) != row.receipt_hash
    ):
        from meta_research.errors import InvariantViolation

        raise InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            message="Stored goal evolution command/receipt hash integrity mismatch.",
        )
    if stored_command != command or canonical_hash(command) != row.command_hash:
        raise OwnerConflict("goal_evolution_effect_conflict")
    return receipt


def _validate_arrangement_kinds(decisions) -> None:
    for item in decisions:
        if item.kind == "continue" and item.work.state != "cancel_pending":
            continue
        if (
            item.kind == "stop"
            and item.work.kind == "target"
            and item.work.state in {"running", "cancel_pending"}
        ):
            continue
        if item.kind == "do_not_start" and item.work.kind == "target" and item.work.state == "queued":
            continue
        if item.kind == "finish_stage_boundary" and item.work.kind == "stage":
            continue
        raise OwnerConflict("goal_work_decision_invalid")


def _verified_guidance_delivery(
    connection,
    *,
    quest_ref: str,
    author: ResearchRoot,
    delivery_ref: str,
    expected_guide: object = None,
) -> dict[str, object]:
    source = _guidance_delivery_source(connection, delivery_ref)
    binding = source["binding"]
    if (
        source["quest_ref"] != quest_ref
        or binding["identity"]
        != {
            "root_kind": author.kind,
            "run_ref": author.run_ref,
            "operation_ref": author.operation_ref,
        }
        or (expected_guide is not None and source["guide_ref"] != expected_guide)
    ):
        raise OwnerConflict("goal_guidance_cause_unbound")
    return source


def _guidance_delivery_source(connection, delivery_ref: str) -> dict[str, object]:
    row = connection.execute(
        text(
            "SELECT d.*,s.root_kind,s.run_ref,s.operation_ref,s.quest_ref,"
            "s.snapshot_ref,s.snapshot_hash,s.snapshot_json,"
            "c.created_at AS constraint_created_at FROM "
            "hc_guidance_deliveries d JOIN hc_guidance_snapshots s "
            "ON s.snapshot_ref=d.snapshot_ref "
            "JOIN hc_soft_constraints c ON c.constraint_ref=d.constraint_ref "
            "WHERE d.delivery_ref=:delivery_ref"
        ),
        {"delivery_ref": delivery_ref},
    ).first()
    if row is None:
        raise OwnerConflict("goal_guidance_cause_unbound")
    payload = decoded_object(row.snapshot_json)
    if canonical_hash(payload) != row.snapshot_hash:
        raise OwnerConflict("goal_guidance_cause_unbound")
    item = next(
        (
            item
            for item in payload.get("deliveries", [])
            if item.get("delivery_ref") == delivery_ref
        ),
        None,
    )
    if not isinstance(item, dict) or not isinstance(item.get("guide"), dict):
        raise OwnerConflict("goal_guidance_cause_unbound")
    guide = item["guide"]
    guidance = guide.get("guidance")
    original = guidance.get("text") if isinstance(guidance, dict) else None
    if not isinstance(original, str):
        raise OwnerConflict("goal_guidance_cause_unbound")
    guide_ref = {
        key: guide[key]
        for key in (
            "constraint_ref",
            "revision",
            "guidance_hash",
            "receipt_ref",
            "receipt_hash",
        )
    }
    binding = {
        "identity": {
            "root_kind": row.root_kind,
            "run_ref": row.run_ref,
            "operation_ref": row.operation_ref,
        },
        "quest_ref": row.quest_ref,
        "snapshot_ref": row.snapshot_ref,
        "snapshot_hash": row.snapshot_hash,
    }
    parent = payload.get("parent_binding")
    if parent is not None:
        if not isinstance(parent, dict):
            raise OwnerConflict("goal_guidance_cause_unbound")
        original_row = connection.execute(text(
            "SELECT * FROM hc_guidance_snapshots WHERE snapshot_ref=:ref"
        ), {"ref": parent.get("snapshot_ref")}).first()
        if original_row is None:
            raise OwnerConflict("goal_guidance_cause_unbound")
        original_payload = decoded_object(original_row.snapshot_json)
        expected = {"identity": {"root_kind": original_row.root_kind,
            "run_ref": original_row.run_ref, "operation_ref": original_row.operation_ref},
            "quest_ref": original_row.quest_ref, "snapshot_ref": original_row.snapshot_ref,
            "snapshot_hash": original_row.snapshot_hash}
        if (parent != expected or canonical_hash(original_payload) != original_row.snapshot_hash
                or original_row.root_kind != row.root_kind or original_row.run_ref != row.run_ref
                or original_row.quest_ref != row.quest_ref
                or payload.get("operation") != original_payload.get("operation")):
            raise OwnerConflict("goal_guidance_cause_unbound")
        binding = parent
    return {
        "quest_ref": row.quest_ref,
        "binding": binding,
        "guide_ref": guide_ref,
        "original_text": original,
        "semantic_scope": guidance.get("semantic_scope"),
        "read_at": row.read_at,
        "created_at": row.created_at,
        "constraint_created_at": row.constraint_created_at,
    }


def _required_ref(value: object, code: str, *, maximum: int = 256) -> None:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise OwnerConflict(code)
