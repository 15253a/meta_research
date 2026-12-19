from __future__ import annotations

import re

from sqlalchemy import text

from meta_research.human_guidance import (
    FrozenGuidanceBinding, GuidanceRuntimeScope, StageGuidanceOperation,
    TargetGuidanceOperation, VerifiedGuidanceWork,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, decoded_object
from meta_research.provider_supervisor import provider_operation_ref


class GuidanceRuntimeMixin:
    def root_human_response_events(self, scope: GuidanceRuntimeScope):
        from meta_research.work_materials import quest_material_aliases

        verified = self._verify_root_agent_runtime_scope(**scope.as_dict(),
            allowed_statuses=frozenset({"admitted", "executed", "running", "suspended"}))
        quest_ref = verified["quest_ref"]
        with self._database.read() as connection:
            effects = connection.execute(text(
                "SELECT request_ref, effect_id, operation_binding_json, operation_binding_hash "
                "FROM owner_human_request_open_effects WHERE issuer='agent_runtime' "
                "AND waiter_ref=:waiter ORDER BY created_at, request_ref"
            ), {"waiter": "root_run:" + scope.run_ref}).all()
            material_entries = (
                quest_material_aliases(connection, quest_ref, visible_only=False)
                if quest_ref
                else []
            )
            hidden_refs = {
                entry.reference_ref
                for entry in material_entries
                if not (entry.ready and entry.visible_to_agents)
            }
            visible_alias_by_ref = {
                entry.reference_ref: entry.material_key
                for entry in material_entries
                if entry.ready and entry.visible_to_agents
            }
            hidden_paths: set[str] = set()
            if hidden_refs:
                hidden_rows = connection.execute(
                    text(
                        "SELECT r.reference_ref, r.selection_json "
                        "FROM hc_work_material_references r "
                        "WHERE r.visible_to_agents = 0"
                    )
                ).all()
                for hrow in hidden_rows:
                    if hrow.reference_ref not in hidden_refs:
                        continue
                    try:
                        sel = decoded_object(hrow.selection_json)
                    except (TypeError, ValueError):
                        continue
                    abs_path = sel.get("absolute_path")
                    if isinstance(abs_path, str) and abs_path:
                        hidden_paths.add(abs_path)
        events = []
        for effect in effects:
            binding = decoded_object(effect.operation_binding_json)
            if canonical_hash(binding) != effect.operation_binding_hash:
                raise OwnerConflict("root_human_request_operation_binding_invalid")
            if (binding.get("root_kind") != scope.root_kind
                    or binding.get("task_ref") != scope.run_ref
                    or binding.get("root_session_ref") != scope.root_session_ref
                    or binding.get("quest_ref") != quest_ref):
                continue
            request = self.query_human_request(effect.request_ref)
            if request is None or request.get("current") is not True:
                continue
            for response in request["responses"]:
                delivery = response.get("delivery")
                projected_delivery = None
                if isinstance(delivery, dict):
                    projected_delivery = {}
                    for name in ("reply_file", "uploaded_files", "linked_locators", "work_materials"):
                        if name not in delivery:
                            continue
                        if name == "work_materials":
                            raw_wm = delivery.get(name)
                            if isinstance(raw_wm, list):
                                visible_wm = []
                                for item in raw_wm:
                                    if not isinstance(item, dict):
                                        continue
                                    ref = str(item.get("reference_ref") or "")
                                    alias = visible_alias_by_ref.get(ref)
                                    if alias is None:
                                        continue
                                    visible_wm.append({"reference_ref": alias, "material_key": alias})
                                if visible_wm:
                                    projected_delivery[name] = visible_wm
                        elif name == "linked_locators":
                            raw_links = delivery.get(name)
                            if isinstance(raw_links, list):
                                kept_links = [
                                    item for item in raw_links
                                    if not (isinstance(item, dict) and item.get("locator") in hidden_paths)
                                ]
                                if kept_links:
                                    projected_delivery[name] = kept_links
                        elif name == "uploaded_files":
                            raw_uploads = delivery.get(name)
                            if isinstance(raw_uploads, list):
                                kept_uploads = [
                                    item for item in raw_uploads
                                    if not (
                                        isinstance(item, dict)
                                        and isinstance(item.get("path"), str)
                                        and any(
                                            hp.endswith("/" + item["path"]) or hp == item["path"]
                                            for hp in hidden_paths
                                        )
                                    )
                                ]
                                if kept_uploads:
                                    projected_delivery[name] = kept_uploads
                        else:
                            projected_delivery[name] = delivery[name]
                events.append({
                    "kind": "human_request_response", "request_ref": effect.request_ref,
                    "response_ref": response["response_ref"], "effect_id": effect.effect_id,
                    "prepared_at": response["created_at"],
                    "decision": response["decision"], "note": response["note"],
                    "facts": response["facts"],
                    **({"delivery": projected_delivery} if projected_delivery else {}),
                })
        return events

    def verify_stage_guidance_operation(self, operation: StageGuidanceOperation) -> VerifiedGuidanceWork:
        scope = operation.scope
        name = operation.operation_name
        if (scope.root_kind not in {"idea", "plan", "bundle", "reasoning"}
                or not isinstance(operation.job_ref, str) or not operation.job_ref
                or not isinstance(name, str)
                or not (name == "primary"
                    or scope.root_kind == "bundle" and re.fullmatch(r"(?:dispatch|target-batch)-[1-9][0-9]*", name)
                    or scope.root_kind == "reasoning" and name == "autonomous-resume")):
            raise OwnerConflict("guidance_operation_invalid")
        verified = self.verify_root_agent_runtime_scope(**scope.as_dict())
        with self._database.read() as connection:
            units = connection.execute(text(
                "SELECT * FROM ar_provider_units WHERE run_ref=:run_ref "
                "AND attempt_ref=:attempt_ref AND fence_ref=:fence_ref "
                "AND operation_ref=:job_ref AND status='active' "
                "AND (:unit_ref IS NULL OR unit_ref=:unit_ref)"
            ), {**scope.as_dict(), "job_ref": operation.job_ref, "unit_ref": operation.unit_ref}).all()
            run = connection.execute(text(
                "SELECT request_ref FROM ar_stage_runs WHERE run_ref=:run_ref AND stage=:root_kind"
            ), scope.as_dict()).first()
        unit_kind = scope.root_kind + ("_primary" if name == "primary" else "_review")
        if len(units) != 1 or units[0].unit_kind != unit_kind or run is None:
            raise OwnerConflict("guidance_provider_unit_unbound")
        if scope.root_kind == "bundle" and name != "primary":
            from meta_research.owners.common import canonical_hash
            expected = "provider_unit_" + canonical_hash({
                "operation_ref": operation.job_ref, "operation_name": name,
                "attempt_ref": scope.attempt_ref,
            })[:64]
            if units[0].unit_ref != expected:
                raise OwnerConflict("guidance_provider_unit_unbound")
        if name == "autonomous-resume":
            stage_run = self.query_reasoning_stage_run(run.request_ref)
            if (
                stage_run is None
                or stage_run.attempt_ref != scope.attempt_ref
                or stage_run.fence_ref != scope.fence_ref
                or stage_run.autonomous_checkpoint is None
            ):
                raise OwnerConflict("guidance_provider_unit_unbound")
        return VerifiedGuidanceWork(scope.root_kind, scope.run_ref,
            verified["quest_ref"], run.request_ref)

    def reasoning_primary_completion_operation(
        self, scope: GuidanceRuntimeScope,
    ) -> tuple[StageGuidanceOperation, VerifiedGuidanceWork]:
        if scope.root_kind != "reasoning":
            raise OwnerConflict("guidance_operation_invalid")
        with self._database.read_snapshot():
            verified = self.verify_root_agent_runtime_scope(**scope.as_dict())
            with self._database.read() as connection:
                request_ref = connection.execute(text(
                    "SELECT request_ref FROM ar_stage_runs WHERE run_ref=:run_ref AND stage='reasoning'"
                ), {"run_ref": scope.run_ref}).scalar_one_or_none()
            run = self.query_reasoning_stage_run(request_ref) if request_ref else None
            if (run is None or run.primary_draft is None
                    or run.attempt_ref != scope.attempt_ref or run.fence_ref != scope.fence_ref
                    or run.primary_invocation.status != "completed"):
                raise OwnerConflict("guidance_provider_unit_unbound")
            source_ref = run.primary_draft.primary_provider_unit_ref
            if source_ref is None:
                raise OwnerConflict("reasoning_primary_source_missing")
            with self._database.read() as connection:
                unit = connection.execute(text(
                    "SELECT * FROM ar_provider_units WHERE unit_ref=:ref"
                ), {"ref": source_ref}).first()
            if unit is None:
                raise OwnerConflict("reasoning_primary_source_invalid")
            return (StageGuidanceOperation(scope, unit.operation_ref, "primary", source_ref),
                VerifiedGuidanceWork("reasoning", scope.run_ref, verified["quest_ref"], request_ref))


    def verify_reasoning_primary_completion_operation(
        self, operation: StageGuidanceOperation,
    ) -> VerifiedGuidanceWork:
        expected, work = self.reasoning_primary_completion_operation(operation.scope)
        if operation != expected:
            raise OwnerConflict("guidance_provider_unit_unbound")
        return work

    def verify_target_guidance_preparation(self, operation: TargetGuidanceOperation) -> VerifiedGuidanceWork:
        scope = operation.scope
        if scope.root_kind != "target" or type(operation.generation) is not int or operation.generation < 1:
            raise OwnerConflict("guidance_operation_invalid")
        verified = self._verify_root_agent_runtime_scope(
            **scope.as_dict(), allowed_statuses=frozenset({"admitted", "executed", "running"}),
        )
        with self._database.read() as connection:
            run = connection.execute(text(
                "SELECT status,native_session_ref FROM ar_harness_runs WHERE run_ref=:run_ref"
            ), {"run_ref": scope.run_ref}).one()
            generation = int(connection.execute(text(
                "SELECT COALESCE(MAX(generation),0)+1 FROM ar_harness_provider_operations "
                "WHERE run_ref=:run_ref"
            ), {"run_ref": scope.run_ref}).scalar_one())
            continuation = None
            if run.status == "running" and operation.resume:
                from meta_research.owners.agent_runtime_harness import _target_root_human_request_continuation_generation
                continuation = _target_root_human_request_continuation_generation(connection, scope.run_ref)
        if (operation.generation != generation
                or operation.operation_ref != provider_operation_ref(scope.run_ref, "harness_turn", generation)
                or (not operation.resume and (run.status != "admitted" or run.native_session_ref is not None))
                or (operation.resume and (run.native_session_ref is None
                    or run.status not in {"executed", "running"}
                    or run.status == "running" and continuation != generation))):
            raise OwnerConflict("guidance_target_preparation_stale")
        return VerifiedGuidanceWork("target", scope.run_ref, verified["quest_ref"], verified["target_ref"])

    def verify_guidance_read_scope(
        self, scope: GuidanceRuntimeScope, binding: FrozenGuidanceBinding, *, reconcile: bool = False,
    ) -> VerifiedGuidanceWork:
        if (scope.root_kind != binding.identity.root_kind or scope.run_ref != binding.identity.run_ref):
            raise OwnerConflict("guidance_snapshot_unbound")
        verified = (self.verify_root_agent_human_request_reconcile_scope
            if reconcile else self.verify_root_agent_runtime_scope)(**scope.as_dict())
        if verified["quest_ref"] != binding.quest_ref:
            raise OwnerConflict("guidance_snapshot_unbound")
        with self._database.read() as connection:
            row = connection.execute(text(
                "SELECT snapshot_json,snapshot_hash FROM hc_guidance_snapshots WHERE snapshot_ref=:ref"
            ), {"ref": binding.snapshot_ref}).first()
            if row is None or row.snapshot_hash != binding.snapshot_hash:
                raise OwnerConflict("guidance_snapshot_unbound")
            payload = decoded_object(row.snapshot_json)
            if scope.root_kind == "target":
                operation = connection.execute(text(
                    "SELECT status FROM ar_harness_provider_operations WHERE operation_ref=:operation_ref "
                    "AND run_ref=:run_ref"
                ), vars(binding.identity)).first()
                if operation is None or (not reconcile and operation.status != "running"):
                    raise OwnerConflict("guidance_operation_stale")
            elif not reconcile:
                spec = payload["operation"]
                self.verify_stage_guidance_operation(StageGuidanceOperation(
                    scope, spec["job_ref"], spec["operation_name"], spec["unit_ref"],
                ))
        return VerifiedGuidanceWork(scope.root_kind, scope.run_ref,
            binding.quest_ref, payload["provenance_ref"])
