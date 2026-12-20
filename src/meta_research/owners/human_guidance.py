from __future__ import annotations

import time
from pathlib import Path

from sqlalchemy import text

from meta_research.human_guidance import (
    FrozenGuidanceBinding, FrozenGuidanceCut, FrozenGuidanceDelivery,
    GuidanceOperationIdentity, GuidanceRuntimeScope, StageGuidanceOperation,
    TargetGuidanceOperation, GUIDANCE_DOCUMENT_MAX_BYTES,
    normalize_guidance_scope,
)
from meta_research.owners.common import (
    OwnerConflict, canonical_hash, canonical_json, decoded_object,
    deterministic_short_ref, new_ref,
)
from meta_research.owners.human_collaboration_ladder import guidance_binding_from_row
from meta_research.quest_goal import ResearchRoot


class HumanGuidanceMixin:
    def root_input_order(self, scope):
        return self._agent_runtime.query_root_input_order(
            run_ref=scope.run_ref, root_session_ref=scope.root_session_ref)

    def human_response_events(self, *, scope):
        return self._agent_runtime.root_human_response_events(scope)

    def prepare_live_guidance(self, *, scope, binding):
        from meta_research.owners.live_guidance import prepare_live_guidance
        return prepare_live_guidance(self, scope=scope, binding=binding)

    def bind_reasoning_completion_conditions(
        self, *, operation: StageGuidanceOperation | GuidanceRuntimeScope, submission_ref: str,
        output: dict[str, object], payload_hash: str,
    ) -> StageGuidanceOperation:
        scope = operation if isinstance(operation, GuidanceRuntimeScope) else operation.scope
        if scope.root_kind != "reasoning" or not submission_ref:
            raise OwnerConflict("reasoning_completion_conditions_invalid")
        local_primary = isinstance(operation, GuidanceRuntimeScope) or operation.operation_name == "primary"
        with self._database.fenced_write() as connection:
            if isinstance(operation, GuidanceRuntimeScope):
                operation, work = self._agent_runtime.reasoning_primary_completion_operation(operation)
            elif local_primary:
                work = self._agent_runtime.verify_reasoning_primary_completion_operation(operation)
            else:
                work = self._agent_runtime.verify_stage_guidance_operation(operation)
            cut = (self.recover_operation_guidance(operation.identity) if local_primary
                   else self.freeze_operation_guidance(operation))
            if cut.binding.quest_ref != work.quest_ref or cut.provenance_ref != work.provenance_ref:
                raise OwnerConflict("guidance_snapshot_unbound")
            if cut.direction_cut is None:
                raise OwnerConflict("goal_direction_cut_missing")
            binding = {
                "scope": operation.scope.as_dict(),
                "guidance_binding": cut.binding.as_dict(),
                "output_hash": canonical_hash(output),
                "payload_hash": payload_hash,
                "conditions": cut.direction_cut["conditions"],
            }
            row = connection.execute(text(
                "SELECT * FROM hc_reasoning_completion_conditions "
                "WHERE submission_ref=:submission_ref"
            ), {"submission_ref": submission_ref}).first()
            if row is not None:
                if (decoded_object(row.binding_json) != binding
                        or row.binding_hash != canonical_hash(binding)):
                    raise OwnerConflict("reasoning_completion_conditions_conflict")
                return operation
            connection.execute(text(
                "INSERT INTO hc_reasoning_completion_conditions "
                "(submission_ref,binding_json,binding_hash) VALUES "
                "(:submission_ref,:binding_json,:binding_hash)"
            ), {"submission_ref": submission_ref,
                "binding_json": canonical_json(binding),
                "binding_hash": canonical_hash(binding)})
        return operation

    def submit_human_guidance(
        self, *, quest_ref: str, original_text: str, strength: int = 3,
        idempotency_key: str, work_materials=None, proposal_ref: str | None = None,
        expected_proposal_hash: str | None = None,
        semantic_scope: dict[str, object] | None = None,
    ) -> dict[str, object]:
        if proposal_ref is not None or expected_proposal_hash is not None:
            if proposal_ref is None or expected_proposal_hash is None:
                raise OwnerConflict("guidance_confirmation_required")
            proposal = self._collaboration_ladder._query_agent_proposal(proposal_ref)
            document = proposal["proposal"]
            if (document.get("text") != original_text
                    or document.get("strength") != strength
                    or document.get("work_materials") != work_materials):
                raise OwnerConflict("guidance_confirmation_stale")
            converted = self.convert_agent_proposal_to_soft_constraint(
                proposal_ref, expected_scope_ref="quest:" + quest_ref,
                expected_proposal_hash=expected_proposal_hash,
                idempotency_key=idempotency_key, strength=strength)
            return converted["soft_constraint"]
        materialized, commit = self._guidance_material_committer(quest_ref, work_materials, idempotency_key)
        result = self._collaboration_ladder.submit_human_guidance(
            quest_ref=quest_ref, original_text=original_text, strength=strength,
            idempotency_key=idempotency_key, work_materials=materialized, material_committer=commit,
            semantic_scope=semantic_scope,
        )
        self._decorate_guidance_projection(result)
        return result

    def _guidance_material_committer(self, quest_ref, work_materials, idempotency_key):
        commit = None
        materialized = work_materials
        if work_materials is not None:
            from meta_research.work_materials import MaterialSubmission
            submission = MaterialSubmission.parse(work_materials)
            if submission.receiver.get("kind") not in {"current", "quest"} or submission.receiver.get("quest_ref") != quest_ref:
                raise OwnerConflict("material_receiver_invalid")
            if submission.uploads:
                materialized = self._materialize_work_material_command(
                    command=work_materials,
                    key=idempotency_key,
                    anchor_kind="guidance",
                    anchor_ref="pending",
                    quest_ref=quest_ref,
                )
            with self._database.read() as connection:
                replay = self._material_replay(connection, idempotency_key, materialized)
            if replay is None:
                self._prepare_material_submission(materialized)
            def commit(connection, constraint_ref):
                self._insert_material_submission(connection, command=materialized, key=idempotency_key,
                    anchor_kind="guidance", anchor_ref=constraint_ref)
        return materialized, commit

    def freeze_operation_guidance(
        self, operation: StageGuidanceOperation | TargetGuidanceOperation,
    ) -> FrozenGuidanceCut:
        identity = operation.identity
        verifier = (
            self._agent_runtime.verify_stage_guidance_operation
            if isinstance(operation, StageGuidanceOperation)
            else self._agent_runtime.verify_target_guidance_preparation
        )
        with self._database.fenced_write() as connection:
            work = verifier(operation)
            row = connection.execute(text(
                "SELECT * FROM hc_guidance_snapshots WHERE root_kind=:root_kind "
                "AND run_ref=:run_ref AND operation_ref=:operation_ref"
            ), vars(identity)).first()
            if row is not None:
                cut = _cut(row)
                if cut.binding.quest_ref != work.quest_ref:
                    raise OwnerConflict("guidance_snapshot_unbound")
                return cut
            author = ResearchRoot(
                kind=operation.scope.root_kind,
                run_ref=operation.scope.run_ref,
                attempt_ref=operation.scope.attempt_ref,
                root_session_ref=operation.scope.root_session_ref,
                fence_ref=operation.scope.fence_ref,
                runtime_binding_hash=operation.scope.runtime_binding_hash,
                operation_ref=identity.operation_ref,
            )
            direction_cut = self._research_graph.freeze_quest_direction(
                connection=connection,
                quest_ref=work.quest_ref,
                author=author,
            )
            rows = connection.execute(text(
                "SELECT * FROM hc_soft_constraints WHERE scope_ref=:scope_ref "
                "AND status='active' ORDER BY constraint_ref, revision"
            ), {"scope_ref": "quest:" + work.quest_ref}).all()
            deliveries = []
            for guide_row in rows:
                guide = guidance_binding_from_row(guide_row)
                scope_value = guide["guidance"].get("semantic_scope")
                applies = scope_value is None or guidance_applies_to_work(connection, scope_value, work)
                prior = connection.execute(text(
                    "SELECT feedback_json FROM hc_guidance_treatments WHERE "
                    "root_kind=:root_kind AND run_ref=:run_ref AND "
                    "constraint_ref=:constraint_ref AND revision=:revision "
                    "AND guidance_hash=:guidance_hash"
                ), {"root_kind": work.root_kind, "run_ref": work.run_ref,
                    "constraint_ref": guide_row.constraint_ref,
                    "revision": guide_row.revision, "guidance_hash": guide_row.guidance_hash,
                }).first()
                deliveries.append(FrozenGuidanceDelivery(
                    new_ref("guidance_delivery"), canonical_json(guide), applies and prior is None,
                    None if prior is None else prior.feedback_json,
                    applies, "legacy_unconfirmed" if scope_value is None else "confirmed",
                ))
            snapshot_ref = new_ref("guidance_snapshot")
            payload = {
                "identity": vars(identity), "quest_ref": work.quest_ref,
                "provenance_ref": work.provenance_ref,
                "operation": ({"job_ref": operation.job_ref,
                    "operation_name": operation.operation_name, "unit_ref": operation.unit_ref}
                    if isinstance(operation, StageGuidanceOperation)
                    else {"generation": operation.generation, "resume": operation.resume}),
                "deliveries": [item.as_dict() for item in deliveries],
                "direction_cut": direction_cut,
            }
            snapshot_hash = canonical_hash(payload)
            now = time.time()
            connection.execute(text(
                "INSERT INTO hc_guidance_snapshots VALUES "
                "(:snapshot_ref,:root_kind,:run_ref,:operation_ref,:quest_ref,"
                ":snapshot_json,:snapshot_hash,:now)"
            ), {**vars(identity), "snapshot_ref": snapshot_ref, "quest_ref": work.quest_ref,
                "snapshot_json": canonical_json(payload), "snapshot_hash": snapshot_hash,
                "now": now,
            })
            for delivery in deliveries:
                guide = decoded_object(delivery.guide_json)
                connection.execute(text(
                    "INSERT INTO hc_guidance_deliveries (delivery_ref,snapshot_ref,"
                    "constraint_ref,revision,guidance_hash,needs_treatment,created_at) "
                    "VALUES (:delivery_ref,:snapshot_ref,:constraint_ref,:revision,"
                    ":guidance_hash,:needs_treatment,:now)"
                ), {"delivery_ref": delivery.delivery_ref, "snapshot_ref": snapshot_ref,
                    "constraint_ref": guide["constraint_ref"], "revision": guide["revision"],
                    "guidance_hash": guide["guidance_hash"],
                    "needs_treatment": int(delivery.needs_treatment), "now": now,
                })
            self._feed.record(connection, "human_collaboration.guidance_prepared", {
                "snapshot_ref": snapshot_ref, "quest_ref": work.quest_ref,
                "run_ref": work.run_ref, "operation_ref": identity.operation_ref,
            })
            return FrozenGuidanceCut(FrozenGuidanceBinding(
                identity, work.quest_ref, snapshot_ref, snapshot_hash,
            ), work.provenance_ref, tuple(deliveries), direction_cut)

    def authorize_quest_goal_operation(
        self, *, scope: GuidanceRuntimeScope, binding: FrozenGuidanceBinding,
        reconcile: bool = False,
    ) -> FrozenGuidanceCut:
        cut = self._authorize_guidance(scope, binding, reconcile=reconcile)
        if cut.direction_cut is None:
            raise OwnerConflict("goal_direction_cut_missing")
        return cut

    def recover_operation_guidance(
        self, identity: GuidanceOperationIdentity,
    ) -> FrozenGuidanceCut:
        with self._database.read() as connection:
            row = connection.execute(text(
                "SELECT * FROM hc_guidance_snapshots WHERE root_kind=:root_kind "
                "AND run_ref=:run_ref AND operation_ref=:operation_ref"
            ), vars(identity)).first()
            if row is None:
                raise OwnerConflict("guidance_snapshot_missing")
            return _cut(row)

    def verify_frozen_guidance_binding(self, binding: FrozenGuidanceBinding) -> None:
        if not isinstance(binding, FrozenGuidanceBinding):
            raise OwnerConflict("guidance_snapshot_binding_invalid")
        cut = self.recover_operation_guidance(binding.identity)
        if cut.binding != binding:
            raise OwnerConflict("guidance_snapshot_binding_invalid")

    def read_operation_guidance(
        self, *, scope: GuidanceRuntimeScope, binding: FrozenGuidanceBinding,
        delivery_ref: str | None = None, effect_id: str | None = None,
        offset: int = 0, limit: int = GUIDANCE_DOCUMENT_MAX_BYTES,
        reconcile: bool = False,
    ) -> dict[str, object]:
        if (type(offset) is not int or offset < 0 or type(limit) is not int
                or not 1 <= limit <= GUIDANCE_DOCUMENT_MAX_BYTES):
            raise OwnerConflict("guidance_read_bounds_invalid")
        cut = self._authorize_guidance(scope, binding, reconcile=reconcile)
        if delivery_ref is None:
            if reconcile or effect_id is not None or offset != 0:
                raise OwnerConflict("guidance_delivery_required", {
                    "category": "arguments",
                    "message": "delivery_ref is required with effect_id, offset or reconciliation.",
                    "correction": "List without effect_id at offset=0, then select a delivery_ref. This call did not start an effect.",
                    "execution_stage": "before_effect_lookup", "call_execution": "not_started", "effect_status": "not_applied",
                })
            return {"summary_only": True,
                "deliveries": [_summary(item) for item in cut.deliveries]}
        delivery = _delivery(cut, delivery_ref)
        guide = decoded_object(delivery.guide_json)
        sanitized_guidance = _sanitized_guidance_body(guide["guidance"])
        document = canonical_json(sanitized_guidance).encode("utf-8")
        if offset >= len(document) or document[offset] & 0xC0 == 0x80:
            raise OwnerConflict("guidance_read_bounds_invalid")
        command = {"delivery_ref": delivery_ref, "offset": offset, "limit": limit}
        effective_effect_id = effect_id
        if effective_effect_id is None and not reconcile:
            effective_effect_id = "delivery-read:" + canonical_hash(
                {"delivery_ref": delivery_ref, "offset": offset, "limit": limit}
            )
        key = _effect_key(binding, "read", effective_effect_id)
        with self._database.read_snapshot() as connection:
            replay = _effect(connection, key, "read", command)
            if replay is not None:
                live_materials = _live_guidance_materials(
                    connection,
                    quest_ref=binding.quest_ref,
                    constraint_ref=guide["constraint_ref"],
                )
                return _project_guidance_read_public(replay, materials=live_materials)
            if reconcile:
                raise OwnerConflict("guidance_effect_not_found")
        end = min(len(document), offset + limit)
        while end < len(document) and document[end] & 0xC0 == 0x80:
            end -= 1
        if end == offset:
            raise OwnerConflict("guidance_read_bounds_invalid")
        with self._database.fenced_write() as connection:
            replay = _effect(connection, key, "read", command)
            if replay is not None:
                live_materials = _live_guidance_materials(
                    connection,
                    quest_ref=binding.quest_ref,
                    constraint_ref=guide["constraint_ref"],
                )
                return _project_guidance_read_public(replay, materials=live_materials)
            pages = connection.execute(text(
                "SELECT start_offset,end_offset FROM hc_guidance_read_pages "
                "WHERE delivery_ref=:delivery_ref ORDER BY start_offset"
            ), {"delivery_ref": delivery_ref}).all()
            covered = 0
            for start, stop in sorted([(r.start_offset, r.end_offset) for r in pages]
                    + [(offset, end)]):
                if start > covered:
                    break
                covered = max(covered, stop)
            full_read = covered == len(document)
            payload = {
                "binding": binding.as_dict(), "delivery_ref": delivery_ref,
                "guide_ref": {key: guide[key] for key in (
                    "constraint_ref", "revision", "guidance_hash", "receipt_ref", "receipt_hash")},
                "strength": sanitized_guidance.get("strength", 3),
                "assistant_understanding": sanitized_guidance.get("assistant_understanding"),
                "semantic_scope": sanitized_guidance.get("semantic_scope"),
                "preserve_conditions": sanitized_guidance.get("preserve_conditions", []),
                "scope_confirmation": delivery.scope_confirmation,
                "guidance_status": delivery.guidance_status,
                "applies_to_work": delivery.applies_to_work,
                "background_only": not delivery.applies_to_work,
                "text": document[offset:end].decode("utf-8"), "offset": offset,
                "next_offset": None if end == len(document) else end,
                "complete": end == len(document),
                "full_read": full_read, "document_length": len(document),
                "needs_treatment": delivery.needs_treatment,
                "prior_treatment": None if delivery.prior_treatment_json is None
                    else decoded_object(delivery.prior_treatment_json),
                "goal_assessments": [_assessment_summary(item) for item in current_guidance_assessments(
                    connection, constraint_ref=guide["constraint_ref"], revision=guide["revision"],
                    guidance_hash=guide["guidance_hash"])] if full_read else [],
                "received": True,
            }
            receipt = _record_effect(connection, key, "read", command, payload)
            connection.execute(text(
                "INSERT INTO hc_guidance_read_pages VALUES (:key,:delivery_ref,:start,:end)"
            ), {"key": key, "delivery_ref": delivery_ref, "start": offset, "end": end})
            connection.execute(text(
                "UPDATE hc_guidance_deliveries SET received_at=COALESCE(received_at,:now),"
                "read_at=CASE WHEN :full_read THEN COALESCE(read_at,:now) ELSE read_at END "
                "WHERE delivery_ref=:delivery_ref"
            ), {"delivery_ref": delivery_ref, "now": time.time(), "full_read": full_read})
            self._feed.record(connection, "human_collaboration.guidance_read", {
                "delivery_ref": delivery_ref, "full_read": full_read,
                "quest_ref": binding.quest_ref,
            })
            live_materials = _live_guidance_materials(
                connection,
                quest_ref=binding.quest_ref,
                constraint_ref=guide["constraint_ref"],
            )
            return _project_guidance_read_public(receipt, materials=live_materials)

    def reconcile_operation_guidance(
        self,
        *,
        scope: GuidanceRuntimeScope,
        binding: FrozenGuidanceBinding,
        kind: str,
        effect_id: str,
        delivery_ref: str | None = None,
    ) -> dict[str, object] | None:
        if kind not in {"read", "feedback"}:
            raise OwnerConflict("guidance_effect_conflict")
        cut = self._authorize_guidance(scope, binding, reconcile=True)
        if delivery_ref is not None:
            _delivery(cut, delivery_ref)
        key = _effect_key(binding, kind, effect_id)
        with self._database.read_snapshot() as connection:
            row = connection.execute(
                text("SELECT * FROM hc_guidance_effects WHERE effect_key=:key"),
                {"key": key},
            ).first()
            if row is None:
                return None
            if row.kind != kind or (delivery_ref is not None and row.delivery_ref != delivery_ref):
                raise OwnerConflict("guidance_effect_conflict")
            receipt = decoded_object(row.receipt_json)
            if canonical_hash(receipt) != row.receipt_hash:
                raise OwnerConflict("guidance_receipt_invalid")
            if kind == "read":
                guide_ref = receipt.get("guide_ref") if isinstance(receipt.get("guide_ref"), dict) else {}
                constraint_ref = str(guide_ref.get("constraint_ref") or "")
                live_materials = (
                    _live_guidance_materials(
                        connection,
                        quest_ref=binding.quest_ref,
                        constraint_ref=constraint_ref,
                    )
                    if constraint_ref
                    else []
                )
                return _project_guidance_read_public(receipt, materials=live_materials)
            return receipt

    def feedback_operation_guidance(
        self, *, scope: GuidanceRuntimeScope, binding: FrozenGuidanceBinding,
        delivery_ref: str, effect_id: str, understanding: str, reasons: str,
        disposition: str, changes: str = "", continuing_work: str = "",
        goal_impact: str | None = None,
        resolves_receipts: list[str] | None = None,
        reconcile: bool = False,
    ) -> dict[str, object]:
        normalized_changes = "" if changes is None else changes
        normalized_continuing_work = "" if continuing_work is None else continuing_work
        command = {"delivery_ref": delivery_ref, "understanding": understanding,
            "changes": normalized_changes, "continuing_work": normalized_continuing_work,
            "reasons": reasons,
            "disposition": disposition,
            **({} if goal_impact is None else {"goal_impact": goal_impact}),
            **({} if resolves_receipts is None else {"resolves_receipts": resolves_receipts})}
        if (any(not isinstance(command[key], str) or not command[key].strip()
                    or len(command[key]) > 8192
                for key in ("understanding", "reasons"))
                or any(not isinstance(command[key], str) or len(command[key]) > 8192
                    for key in ("changes", "continuing_work"))
                or disposition not in {"applied", "considered", "deferred", "goal_alignment_pending"}
                or goal_impact not in {None, "none", "requires_evolution", "undetermined"}
                or disposition == "goal_alignment_pending" and goal_impact == "none"):
            raise OwnerConflict("guidance_feedback_invalid")
        if resolves_receipts is not None and (
                not isinstance(resolves_receipts, list) or not 1 <= len(resolves_receipts) <= 100
                or any(not isinstance(ref, str) or not 1 <= len(ref) <= 96 for ref in resolves_receipts)
                or len(set(resolves_receipts)) != len(resolves_receipts)
                or goal_impact not in {"none", "requires_evolution"}):
            raise OwnerConflict("guidance_resolution_invalid")
        key = _effect_key(binding, "feedback", effect_id)
        with self._database.fenced_write() as connection:
            cut = self._authorize_guidance(scope, binding, reconcile=reconcile)
            delivery = _delivery(cut, delivery_ref)
            replay = _effect(connection, key, "feedback", command)
            if replay is not None:
                return replay
            if reconcile:
                raise OwnerConflict("guidance_effect_not_found")
            guide = decoded_object(delivery.guide_json)
            if not delivery.applies_to_work:
                raise OwnerConflict("guidance_outside_confirmed_scope")
            confirmed_scope = guide["guidance"].get("semantic_scope")
            global_assessment = (confirmed_scope is not None and confirmed_scope["kind"] == "quest"
                or confirmed_scope is None and guide["guidance"].get("strength", 3) == 5)
            impact = goal_impact or ("requires_evolution" if disposition == "goal_alignment_pending"
                else "undetermined" if global_assessment else "none")
            if (impact == "requires_evolution" and confirmed_scope is not None
                    and confirmed_scope["kind"] != "quest"):
                raise OwnerConflict("guidance_goal_scope_confirmation_required")
            if resolves_receipts:
                assessments = {item["receipt"]["receipt_ref"]: item for item in current_guidance_assessments(
                    connection, constraint_ref=guide["constraint_ref"], revision=guide["revision"],
                    guidance_hash=guide["guidance_hash"])}
                if any(ref not in assessments for ref in resolves_receipts):
                    raise OwnerConflict("guidance_resolution_stale")
                if any(assessments[ref].get("goal_impact") not in {None, "undetermined"}
                        for ref in resolves_receipts):
                    raise OwnerConflict("guidance_resolution_invalid")
                reads = connection.execute(text(
                    "SELECT receipt_json FROM hc_guidance_effects WHERE kind='read' AND delivery_ref=:delivery_ref"
                ), {"delivery_ref": delivery_ref}).all()
                observed = {item["receipt_ref"] for read in reads
                    if (value := decoded_object(read.receipt_json)).get("full_read")
                    for item in value.get("goal_assessments", [])}
                if not set(resolves_receipts).issubset(observed):
                    raise OwnerConflict("guidance_resolution_unread")
            params = {"root_kind": binding.identity.root_kind,
                "run_ref": binding.identity.run_ref, "constraint_ref": guide["constraint_ref"],
                "revision": guide["revision"], "guidance_hash": guide["guidance_hash"]}
            prior = connection.execute(text(
                "SELECT feedback_json FROM hc_guidance_treatments WHERE root_kind=:root_kind "
                "AND run_ref=:run_ref AND constraint_ref=:constraint_ref AND revision=:revision "
                "AND guidance_hash=:guidance_hash"
            ), params).first()
            if prior is not None and (not resolves_receipts
                    or decoded_object(prior.feedback_json)["receipt"]["receipt_ref"] not in resolves_receipts):
                raise OwnerConflict("guidance_already_treated")
            payload = {**command, "binding": binding.as_dict(), "guide_ref": {
                key: guide[key] for key in ("constraint_ref", "revision", "guidance_hash",
                    "receipt_ref", "receipt_hash")}, "declared_by_root": True,
                "goal_impact": impact, "goal_update_pending": impact != "none",
                "semantic_scope": confirmed_scope,
            }
            receipt = _record_effect(connection, key, "feedback", command, payload)
            connection.execute(text(
                "INSERT INTO hc_guidance_treatments VALUES (:root_kind,:run_ref,:constraint_ref,"
                ":revision,:guidance_hash,:delivery_ref,:effect_key,:feedback_json,:now) "
                "ON CONFLICT(root_kind,run_ref,constraint_ref,revision,guidance_hash) DO UPDATE SET "
                "delivery_ref=excluded.delivery_ref,effect_key=excluded.effect_key,"
                "feedback_json=excluded.feedback_json,created_at=excluded.created_at"
            ), {**params, "delivery_ref": delivery_ref, "effect_key": key,
                "feedback_json": canonical_json(receipt), "now": time.time()})
            self._feed.record(connection, "human_collaboration.guidance_treated", {
                "delivery_ref": delivery_ref, "quest_ref": binding.quest_ref,
                "disposition": disposition,
            })
            return receipt

    def _authorize_guidance(self, scope, binding, *, reconcile):
        if binding is None:
            raise OwnerConflict("guidance_snapshot_missing")
        self.verify_frozen_guidance_binding(binding)
        self._agent_runtime.verify_guidance_read_scope(scope, binding, reconcile=reconcile)
        from meta_research.owners.live_guidance import with_live_deliveries
        return with_live_deliveries(self, self.recover_operation_guidance(binding.identity))

    def query_guidance_deliveries(self, constraint_ref: str) -> list[dict[str, object]]:
        with self._database.read() as connection:
            rows = connection.execute(text(
                "SELECT d.*,s.root_kind,s.run_ref,s.operation_ref,s.quest_ref,"
                "s.snapshot_json,s.snapshot_hash,t.feedback_json FROM "
                "hc_guidance_deliveries d JOIN hc_guidance_snapshots s USING(snapshot_ref) "
                "LEFT JOIN hc_guidance_treatments t ON t.root_kind=s.root_kind "
                "AND t.run_ref=s.run_ref AND t.constraint_ref=d.constraint_ref "
                "AND t.revision=d.revision AND t.guidance_hash=d.guidance_hash "
                "WHERE d.constraint_ref=:constraint_ref ORDER BY d.created_at,d.delivery_ref"
            ), {"constraint_ref": constraint_ref}).all()
        result = []
        for row in rows:
            delivery = _delivery(_cut(row), row.delivery_ref)
            result.append({"delivery_ref": row.delivery_ref, "root_kind": row.root_kind,
                "run_ref": row.run_ref, "operation_ref": row.operation_ref,
                "prepared_at": row.created_at, "received_at": row.received_at,
                "read_at": row.read_at, "needs_treatment": bool(row.needs_treatment),
                "applies_to_work": delivery.applies_to_work,
                "background_only": not delivery.applies_to_work,
                "scope_confirmation": delivery.scope_confirmation,
                "treatment": None if row.feedback_json is None else decoded_object(row.feedback_json),
            })
        return result


def validate_guidance_scope(connection, quest_ref: str, scope: object) -> dict[str, object]:
    value = normalize_guidance_scope(scope, quest_ref=quest_ref)
    if connection.execute(text("SELECT quest_ref FROM rg_quests WHERE quest_ref=:quest_ref"),
            value).first() is None:
        raise OwnerConflict("guidance_scope_unbound")
    if value["kind"] != "quest":
        question = connection.execute(text(
            "SELECT question_ref FROM rg_questions WHERE quest_ref=:quest_ref AND question_ref=:question_ref "
            "UNION ALL SELECT question_ref FROM rg_manual_questions WHERE quest_ref=:quest_ref AND question_ref=:question_ref "
            "UNION ALL SELECT question_ref FROM rg_autonomous_questions WHERE quest_ref=:quest_ref AND question_ref=:question_ref"
        ), value).first()
        if question is None:
            raise OwnerConflict("guidance_scope_unbound")
    if value["kind"] in {"cycle", "target"}:
        cycle = connection.execute(text(
            "SELECT cycle_ref FROM ae_cycles WHERE quest_ref=:quest_ref "
            "AND question_ref=:question_ref AND cycle_ref=:cycle_ref"
        ), value).first()
        if cycle is None:
            raise OwnerConflict("guidance_scope_unbound")
    if value["kind"] == "target":
        target = connection.execute(text(
            "SELECT t.target_ref FROM rg_targets t JOIN rg_target_graphs g USING(graph_ref) "
            "WHERE t.target_ref=:target_ref AND g.quest_ref=:quest_ref AND g.cycle_ref=:cycle_ref"
        ), value).first()
        if target is None:
            raise OwnerConflict("guidance_scope_unbound")
    return value


def guidance_applies_to_work(connection, scope, work) -> bool:
    value = normalize_guidance_scope(scope, quest_ref=work.quest_ref)
    if value["kind"] == "quest":
        return True
    if work.root_kind == "target":
        row = connection.execute(text(
            "SELECT g.cycle_ref,q.question_ref,t.target_ref FROM rg_targets t "
            "JOIN rg_target_graphs g USING(graph_ref) JOIN ae_stage_run_requests q "
            "ON q.request_ref=g.request_ref WHERE t.target_ref=:ref AND g.quest_ref=:quest_ref"
        ), {"ref": work.provenance_ref, "quest_ref": work.quest_ref}).first()
    else:
        row = connection.execute(text(
            "SELECT cycle_ref,question_ref,NULL AS target_ref FROM ae_stage_run_requests "
            "WHERE request_ref=:ref AND quest_ref=:quest_ref"
        ), {"ref": work.provenance_ref, "quest_ref": work.quest_ref}).first()
    if row is None:
        raise OwnerConflict("guidance_scope_work_unbound")
    return (value["question_ref"] == row.question_ref
        and (value["kind"] == "question" or value["cycle_ref"] == row.cycle_ref)
        and (value["kind"] != "target" or value["target_ref"] == row.target_ref))


def _cut(row) -> FrozenGuidanceCut:
    payload = decoded_object(row.snapshot_json)
    identity = GuidanceOperationIdentity(row.root_kind, row.run_ref, row.operation_ref)
    if (canonical_hash(payload) != row.snapshot_hash
            or payload["identity"] != vars(identity) or payload["quest_ref"] != row.quest_ref):
        raise OwnerConflict("guidance_snapshot_invalid")
    direction_cut = payload.get("direction_cut")
    if direction_cut is not None and not isinstance(direction_cut, dict):
        raise OwnerConflict("guidance_snapshot_invalid")
    return FrozenGuidanceCut(FrozenGuidanceBinding(
        identity, row.quest_ref, row.snapshot_ref, row.snapshot_hash,
    ), payload["provenance_ref"], tuple(FrozenGuidanceDelivery(
        item["delivery_ref"], canonical_json(item["guide"]), item["needs_treatment"],
        None if item["prior_treatment"] is None else canonical_json(item["prior_treatment"]),
        item.get("applies_to_work", True), item.get("scope_confirmation", "legacy_unconfirmed"),
        item.get("guidance_status", "active"),
    ) for item in payload["deliveries"]), direction_cut)


def _delivery(cut, delivery_ref):
    for delivery in cut.deliveries:
        if delivery.delivery_ref == delivery_ref:
            return delivery
    raise OwnerConflict("guidance_delivery_unbound")


def _sanitized_guidance_body(raw_guidance: dict[str, object]) -> dict[str, object]:
    return {
        k: v
        for k, v in raw_guidance.items()
        if k not in {"work_materials", "work_material_refs"}
    }


def _live_guidance_materials(
    connection, *, quest_ref: str, constraint_ref: str
) -> list[dict[str, object]]:
    from meta_research.work_materials import quest_material_aliases

    rows = connection.execute(
        text(
            "SELECT r.reference_ref, r.selection_json, s.command_json "
            "FROM hc_work_material_references r "
            "JOIN hc_work_material_submissions s USING(submission_ref) "
            "WHERE s.anchor_kind='guidance' AND s.anchor_ref=:constraint_ref "
            "AND s.state='ready' AND r.visible_to_agents=1 "
            "ORDER BY s.created_at ASC, r.ordinal ASC, r.reference_ref ASC"
        ),
        {"constraint_ref": constraint_ref},
    ).all()
    if not rows:
        return []
    entries = quest_material_aliases(connection, quest_ref, visible_only=False)
    visible_alias_by_ref = {
        entry.reference_ref: entry.material_key
        for entry in entries
        if entry.ready and entry.visible_to_agents
    }
    materials: list[dict[str, object]] = []
    for row in rows:
        alias = visible_alias_by_ref.get(str(row.reference_ref))
        if alias is None:
            continue
        selection = decoded_object(row.selection_json)
        command = decoded_object(row.command_json)
        materials.append(
            {
                "material_key": alias,
                "reference_ref": alias,
                "description": selection.get("description") or command.get("description", ""),
                "path": selection.get("absolute_path"),
                "reader": {
                    "operation_id": "human_interaction.read",
                    "arguments": {"entry_kind": "materials", "reference_ref": alias},
                },
            }
        )
    return materials


def _sanitize_treatment_public(treatment: dict[str, object] | None) -> dict[str, object] | None:
    if not isinstance(treatment, dict):
        return None
    guide_ref = treatment.get("guide_ref")
    clean_guide_ref = (
        {"constraint_ref": guide_ref.get("constraint_ref"), "revision": guide_ref.get("revision")}
        if isinstance(guide_ref, dict)
        else None
    )
    out: dict[str, object] = {
        "delivery_ref": treatment.get("delivery_ref"),
        "disposition": treatment.get("disposition"),
        "goal_impact": treatment.get("goal_impact"),
        "understanding": treatment.get("understanding"),
        "reasons": treatment.get("reasons"),
        "changes": treatment.get("changes", ""),
        "continuing_work": treatment.get("continuing_work", ""),
        "goal_update_pending": treatment.get("goal_update_pending"),
    }
    if clean_guide_ref is not None:
        out["guide_ref"] = clean_guide_ref
    return out


def _project_guidance_read_public(
    receipt: dict[str, object], *, materials: list[dict[str, object]]
) -> dict[str, object]:
    guide_ref = receipt.get("guide_ref") if isinstance(receipt.get("guide_ref"), dict) else {}
    return {
        "delivery_ref": receipt["delivery_ref"],
        "constraint_ref": guide_ref.get("constraint_ref"),
        "revision": guide_ref.get("revision"),
        "strength": receipt.get("strength", 3),
        "assistant_understanding": receipt.get("assistant_understanding"),
        "semantic_scope": receipt.get("semantic_scope"),
        "preserve_conditions": receipt.get("preserve_conditions", []),
        "scope_confirmation": receipt.get("scope_confirmation"),
        "guidance_status": receipt.get("guidance_status"),
        "applies_to_work": receipt.get("applies_to_work"),
        "background_only": receipt.get("background_only"),
        "text": receipt["text"],
        "offset": receipt["offset"],
        "next_offset": receipt["next_offset"],
        "complete": receipt["complete"],
        "full_read": receipt["full_read"],
        "document_length": receipt["document_length"],
        "needs_treatment": receipt.get("needs_treatment"),
        "prior_treatment": _sanitize_treatment_public(receipt.get("prior_treatment")),
        "goal_assessments": list(receipt.get("goal_assessments") or []),
        "materials": materials,
        "received": bool(receipt.get("received", True)),
    }


def _summary(delivery):
    guide = decoded_object(delivery.guide_json)
    guidance = _sanitized_guidance_body(guide["guidance"])
    return {"delivery_ref": delivery.delivery_ref, "constraint_ref": guide["constraint_ref"],
        "revision": guide["revision"],
        "strength": guidance.get("strength", 3),
        "semantic_scope": guidance.get("semantic_scope"),
        "scope_confirmation": delivery.scope_confirmation,
        "guidance_status": delivery.guidance_status,
        "applies_to_work": delivery.applies_to_work,
        "background_only": not delivery.applies_to_work,
        "needs_treatment": delivery.needs_treatment,
        "reader": {
            "operation_id": "human_guidance.read",
            "arguments": {"delivery_ref": delivery.delivery_ref},
        },
        "prior_treatment": None if delivery.prior_treatment_json is None
            else _sanitize_treatment_public(decoded_object(delivery.prior_treatment_json))}


def current_guidance_assessments(connection, *, constraint_ref, revision, guidance_hash):
    rows = connection.execute(text(
        "SELECT e.receipt_json,e.receipt_hash FROM hc_guidance_effects e "
        "JOIN hc_guidance_deliveries d USING(delivery_ref) WHERE e.kind='feedback' "
        "AND d.constraint_ref=:ref AND d.revision=:revision AND d.guidance_hash=:hash "
        "ORDER BY e.created_at,e.effect_key"
    ), {"ref": constraint_ref, "revision": revision, "hash": guidance_hash}).all()
    receipts = []
    for row in rows:
        receipt = decoded_object(row.receipt_json)
        if canonical_hash(receipt) != row.receipt_hash:
            raise OwnerConflict("guidance_receipt_invalid")
        receipts.append(receipt)
    resolved = {ref for receipt in receipts for ref in receipt.get("resolves_receipts", [])}
    return [receipt for receipt in receipts if receipt["receipt"]["receipt_ref"] not in resolved]


def _assessment_summary(receipt):
    identity = receipt["binding"]["identity"]
    return {"receipt_ref": receipt["receipt"]["receipt_ref"],
        "goal_impact": receipt.get("goal_impact", "undetermined"),
        "root_kind": identity["root_kind"], "run_ref": identity["run_ref"],
        "delivery_ref": receipt["delivery_ref"], "understanding": receipt["understanding"],
        "reasons": receipt["reasons"]}


def _effect_key(binding, kind, effect_id):
    if not isinstance(effect_id, str) or not effect_id or len(effect_id) > 128:
        raise OwnerConflict("guidance_effect_id_invalid", {
            "category": "arguments",
            "message": "effect_id must contain 1–128 characters.",
            "correction": "Supply a stable effect_id for this read or feedback. This call did not start an effect.",
            "execution_stage": "before_effect_lookup", "call_execution": "not_started", "effect_status": "not_applied",
        })
    return deterministic_short_ref(
        "guidance_effect",
        {"identity": vars(binding.identity), "snapshot_ref": binding.snapshot_ref, "kind": kind, "effect_id": effect_id},
    )


def _effect(connection, key, kind, command):
    row = connection.execute(text(
        "SELECT * FROM hc_guidance_effects WHERE effect_key=:key"
    ), {"key": key}).first()
    if row is None:
        return None
    receipt = decoded_object(row.receipt_json)
    if row.kind != kind or row.command_hash != canonical_hash(command):
        raise OwnerConflict("guidance_effect_conflict")
    if canonical_hash(receipt) != row.receipt_hash:
        raise OwnerConflict("guidance_receipt_invalid")
    return receipt


def _record_effect(connection, key, kind, command, payload):
    receipt = {**payload, "receipt": {"issuer": "human_collaboration",
        "kind": "guidance_" + kind, "receipt_ref": new_ref("hc_receipt"),
        "payload_hash": canonical_hash(payload)}}
    connection.execute(text(
        "INSERT INTO hc_guidance_effects VALUES (:key,:kind,:delivery_ref,:command_hash,"
        ":receipt_json,:receipt_hash,:now)"
    ), {"key": key, "kind": kind, "delivery_ref": command["delivery_ref"],
        "command_hash": canonical_hash(command), "receipt_json": canonical_json(receipt),
        "receipt_hash": canonical_hash(receipt), "now": time.time()})
    return receipt
