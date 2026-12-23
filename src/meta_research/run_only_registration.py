"""Read and verify historical unassessed executions."""
from __future__ import annotations

import json
from types import SimpleNamespace

from sqlalchemy import text

from meta_research.bundle_protocol import projection_plain_value
from meta_research.formal_entities import (
    _checkpoint_paths, _default_checkpoint_paths, _ensure_input, _ref, _register_run_checkpoints,
    _variant_declaration, explicit_unexecuted_root_evidence,
    verified_target_input_asset_refs,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.target_content_issue import target_content_issue

SCHEMA = "meta-research/unassessed-execution-inputs/v1"


def _unassessed_inventory(document):
    if explicit_unexecuted_root_evidence(document) is not None:
        return None
    declared = document.get("runs")
    if declared is None:
        return None
    if not isinstance(declared, list) or not declared or len(declared) > 100:
        raise OwnerConflict("target_formal_work_inventory_invalid")
    runs, keys, has_assessment = [], set(), False
    for run in declared:
        if not isinstance(run, dict):
            raise OwnerConflict("target_formal_work_inventory_invalid")
        status = run.get("status", "executed")
        if status in {"blocked", "cancelled", "not_executed"}:
            continue
        key = run.get("run_key")
        if status not in {"executed", "failed"} or not isinstance(key, str) or not key or len(key) > 128 or key in keys:
            raise OwnerConflict("target_formal_work_inventory_invalid")
        keys.add(key)
        revision_ref = run.get("implementation_revision_ref")
        if revision_ref is not None and (
                not isinstance(revision_ref, str)
                or not revision_ref or len(revision_ref) > 1024):
            raise OwnerConflict("target_formal_work_inventory_invalid")
        if 'evaluation' in run:
            raise target_content_issue(
                'target_formal_work_inventory_invalid',
                f"Run {key!r} declares singular key 'evaluation'; use plural 'evaluations' (a list).",
            )
        evaluations = run.get("evaluations", [])
        if not isinstance(evaluations, list) or len(evaluations) > 100:
            raise OwnerConflict("target_formal_work_inventory_invalid")
        for evaluation in evaluations:
            if not isinstance(evaluation, dict) or evaluation.get("status", "executed") not in {
                "executed", "failed", "blocked", "cancelled", "not_executed"
            }:
                raise OwnerConflict("target_formal_work_inventory_invalid")
            has_assessment |= evaluation.get("status", "executed") == "executed"
        _checkpoint_paths(run.get("checkpoint_paths"))
        runs.append(run)
    return runs if runs and not has_assessment else None


def _source_inputs(completion, manifest, target, authority, run, *, source_owner,
                   legacy_input_selection=False):
    proofs = projection_plain_value(completion.handle.accepted_input_asset_proofs)
    from meta_research.formal_run_bindings import manifest_selection_entries, implementation_binding, resolve_local_inputs
    entries = manifest_selection_entries(manifest)
    document = manifest.result_document.as_dict()
    revision_ref, tree_hash = implementation_binding(
        entries, run.get('implementation_paths'), run.get('implementation_revision_ref'),
        declared_runs=document.get('runs', ()), run_key=run['run_key'],
        fallback_revision_ref=manifest.implementation_revision_ref,
        fallback_tree_hash=getattr(manifest, 'implementation_tree_hash', None),
        verify_only=True)
    local_inputs, selected_local = resolve_local_inputs(document, entries, run, verify_only=True)
    defaults = list(dict.fromkeys([
        *completion.handle.accepted_input_target_commit_refs,
        *(proof["selection_ref"] or proof["asset_ref"] for proof in proofs), manifest.implementation_revision_ref,
        revision_ref,
    ]))
    allowed = set(defaults) | verified_target_input_asset_refs(
        source_owner, target_ref=target.target_ref, proofs=proofs)
    selected = run.get("input_refs", defaults if legacy_input_selection else [])
    if isinstance(selected, list) and any(isinstance(ref, str) and ref not in allowed for ref in selected):
        allowed |= verified_target_input_asset_refs(
            source_owner, target_ref=target.target_ref, proofs=[],
            target_commit_refs=completion.handle.accepted_input_target_commit_refs)
    if (not isinstance(selected, list) or any(not isinstance(ref, str) for ref in selected)
            or len(set(selected)) != len(selected) or not set(selected) <= allowed):
        raise OwnerConflict("target_formal_input_reference_invalid")
    inputs = {
        "schema_ref": SCHEMA, "input_refs": list(dict.fromkeys([*selected, *local_inputs])), "run_key": run["run_key"],
        "target_ref": target.target_ref, "target_spec_hash": target.spec_hash,
        "target_run_ref": completion.handle.target_run_ref,
        "completion_ref": completion.completion_ref, "completion_payload_hash": completion.payload_hash,
        "completion_receipt": completion.receipt.as_public_dict(),
        "manifest_ref": manifest.manifest_ref, "manifest_payload_hash": manifest.payload_hash,
        "manifest_receipt": manifest.receipt.as_public_dict(),
        "authority_ref": authority.authority_ref, "authority_hash": authority.authority_hash,
        "implementation_revision_ref": revision_ref,
        "implementation_tree_hash": tree_hash,
        "accepted_input_asset_proofs": proofs,
        "accepted_input_target_commit_refs": list(completion.handle.accepted_input_target_commit_refs),
    }
    from meta_research.formal_entities import produced_selections
    inputs['produced_selections'] = produced_selections(entries,
        [*(run.get('artifact_paths') or []), *(run.get('checkpoint_paths') or [])])
    if selected_local:
        inputs["local_input_selections"] = selected_local
    if not legacy_input_selection:
        inputs["input_selection_recorded"] = "input_refs" in run
    return inputs


def _check_source_rows(connection, completion, manifest, target, authority):
    for table, key, ref, expected in (
        ("ar_target_root_completions", "completion_ref", completion.completion_ref,
         {"payload_hash": completion.payload_hash, "receipt_ref": completion.receipt.receipt_ref,
          "receipt_hash": completion.receipt.payload_hash}),
        ("rm_target_root_completion_manifests", "manifest_ref", manifest.manifest_ref,
         {"payload_hash": manifest.payload_hash, "receipt_ref": manifest.receipt.receipt_ref,
          "receipt_hash": manifest.receipt.payload_hash}),
        ("rg_targets", "target_ref", target.target_ref, {"spec_hash": target.spec_hash}),
        ("rg_target_measurement_domain_authorities", "authority_ref", authority.authority_ref,
         {"authority_hash": authority.authority_hash}),
    ):
        row = connection.execute(text(f"SELECT * FROM {table} WHERE {key}=:ref"), {"ref": ref}).mappings().first()
        if row is None or any(row[name] != value for name, value in expected.items()):
            raise OwnerConflict("target_root_commit_issuer_stale")


def _verify_original_binding_source(owner, proof, run_ref):
    """A reused execution keeps its original immutable AR/RM execution source."""
    if proof.subject_kind != "variant_run" or proof.subject_ref != run_ref:
        raise OwnerConflict("target_formal_reused_run_invalid")
    manifest_ref = proof.inputs.get("manifest_ref")
    if manifest_ref is None:
        return  # Earlier native execution adapters use their own accepted input receipt.
    manifest = owner._target_root_manifest_reader.query(manifest_ref)
    completion = owner._target_root_completion_reader.query_completion_by_ref(proof.inputs.get("completion_ref"))
    if (manifest is None or completion is None or manifest.completion_ref != completion.completion_ref
            or manifest.target_ref != completion.handle.target_ref
            or proof.inputs.get("target_ref") != manifest.target_ref
            or proof.inputs.get("manifest_payload_hash") != manifest.payload_hash
            or proof.inputs.get("completion_ref") != manifest.completion_ref):
        raise OwnerConflict("target_unassessed_execution_integrity_invalid")
    from meta_research.formal_run_bindings import manifest_selection_entries, implementation_binding
    document = manifest.result_document.as_dict()
    raw_runs = document.get('runs')
    declared_runs = raw_runs if isinstance(raw_runs, list) else [{'run_key': 'primary'}]
    selected_run = [
        run for run in declared_runs
        if isinstance(run, dict)
        and run.get('status', 'executed') not in {'blocked', 'cancelled', 'not_executed'}
        and run.get('run_key') == proof.inputs.get('run_key')
    ]
    if len(selected_run) != 1:
        raise OwnerConflict("target_unassessed_execution_integrity_invalid")
    revision, tree_hash = implementation_binding(
        manifest_selection_entries(manifest),
        selected_run[0].get('implementation_paths'),
        selected_run[0].get('implementation_revision_ref'),
        declared_runs=declared_runs,
        run_key=proof.inputs.get('run_key'),
        fallback_revision_ref=manifest.implementation_revision_ref,
        fallback_tree_hash=getattr(manifest, 'implementation_tree_hash', None),
        verify_only=True,
    )
    if (proof.inputs.get('implementation_revision_ref') != revision
            or proof.inputs.get('implementation_tree_hash') != tree_hash):
        raise OwnerConflict("target_unassessed_execution_integrity_invalid")
    target, authority, _, _ = owner._target_root_domain_context(completion=completion,
        manifest=manifest, result_document=manifest.result_document)
    if proof.inputs.get("schema_ref") == SCHEMA:
        runs = _unassessed_inventory(manifest.result_document.as_dict()) or []
        selected = [run for run in runs if run["run_key"] == proof.inputs.get("run_key")]
        if (len(selected) != 1 or selected[0].get("variant_run_ref")
                or _ref("variant_run", completion.completion_ref, selected[0]["run_key"]) != run_ref
                or proof.inputs != _source_inputs(
                    completion, manifest, target, authority, selected[0], source_owner=owner,
                    legacy_input_selection="input_selection_recorded" not in proof.inputs)):
            raise OwnerConflict("target_unassessed_execution_integrity_invalid")


def _resolve_run_variant_declarations(connection, *, runs, target, default_forward=None, default_recipe=None):
    quest_ref = connection.execute(text(
        "SELECT g.quest_ref FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref "
        "WHERE t.target_ref=:ref"), {"ref": target.target_ref}).scalar_one_or_none()
    if not isinstance(quest_ref, str) or not quest_ref:
        raise OwnerConflict("target_formal_variant_declaration_invalid")
    from meta_research.formal_entities import _lookup_declared_baseline
    for run in runs:
        if run.get("variant_run_ref") and not run.get("variant_ref"):
            _variant_declaration(
                run,
                default_forward=default_forward,
                default_recipe=default_recipe,
                verify_only=True,
                target_label=target.target_key,
                target_ref=target.target_ref,
            )
            reused_row = connection.execute(text(
                "SELECT variant_ref FROM rg_variant_runs WHERE variant_run_ref=:ref"),
                {"ref": run["variant_run_ref"]}).first()
            if reused_row is None:
                raise OwnerConflict("target_formal_reused_run_invalid")
            run["variant_ref"] = str(reused_row[0])
            continue
        declaration = _variant_declaration(
            run,
            default_forward=default_forward,
            default_recipe=default_recipe,
            verify_only=True,
            target_label=target.target_key,
            target_ref=target.target_ref,
        )
        if declaration is None:
            continue
        if run.get("variant_ref") or run.get("variant_run_ref"):
            raise OwnerConflict("target_formal_variant_declaration_invalid")
        # Verification only resolves what live acceptance registered.
        baseline_ref = _lookup_declared_baseline(connection, declaration["forward"])
        natural = {"baseline_ref": baseline_ref,
                   "recipe_hash": canonical_hash(declaration["recipe"])}
        row = connection.execute(text(
            "SELECT variant_ref FROM rg_experiment_variants WHERE baseline_ref=:baseline_ref "
            "AND recipe_hash=:recipe_hash"), natural).first()
        if row is None:
            raise OwnerConflict("target_unassessed_execution_missing")
        run["variant_ref"] = str(row[0])


def _verify_runs(connection, *, completion, manifest, target, authority, runs, source_owner):
    from meta_research.owners.research_graph import _accepted_experiment_input_binding

    def ensure(table, key, values):
        row = connection.execute(text(f"SELECT * FROM {table} WHERE {key}=:ref"),
                                 {"ref": values[key]}).mappings().first()
        if row is not None:
            differing = {name for name, value in values.items() if row[name] != value}
            if differing and differing <= {"subject_kind", "subject_ref"} and table == "rg_experiment_asset_roles":
                # A later Owner attribution correction moved this role's
                # current subject; identity, version and receipts must match.
                adjusted = connection.execute(text(
                    "SELECT 1 FROM rg_experiment_asset_role_adjustments "
                    "WHERE role_ref = :ref LIMIT 1"),
                    {"ref": values["role_ref"]}).first()
                if adjusted is None:
                    raise OwnerConflict("target_unassessed_execution_integrity_invalid")
            elif differing:
                raise OwnerConflict("target_unassessed_execution_integrity_invalid")
        else:
            raise OwnerConflict("target_unassessed_execution_missing")

    _check_source_rows(connection, completion, manifest, target, authority)
    from meta_research.formal_run_bindings import manifest_selection_entries
    entries = [entry for entry in manifest_selection_entries(manifest) if entry['role'] == 'checkpoint']
    checkpoint_defaults = _default_checkpoint_paths(
        {run['run_key']: run.get('checkpoint_paths') for run in runs
         if not run.get('variant_run_ref')}, entries, require_explicit=False)
    raw_doc = manifest.result_document.as_dict()
    default_forward = raw_doc.get("baseline")
    default_recipe = None
    _resolve_run_variant_declarations(
        connection, runs=runs, target=target,
        default_forward=default_forward, default_recipe=default_recipe,
    )
    for run in runs:
        if not run.get("variant_ref"):
            raise target_content_issue(
                "target_formal_variant_declaration_invalid",
                f"Run {run['run_key']!r} has no Baseline/Variant attribution. Declare "
                "baseline (per-run or top-level) with an optional variant object, "
                "or supply an existing variant_ref or variant_run_ref.",
                verify_only=True,
            )
    from meta_research.formal_entities import verify_formal_variant_scope
    verify_formal_variant_scope(connection, target_ref=target.target_ref,
        variant_refs=[run["variant_ref"] for run in runs], verify_only=True)
    records = []
    for run in runs:
        variant_ref = run["variant_ref"]
        definition = connection.execute(text("SELECT baseline_ref,recipe_json,recipe_hash FROM "
            "rg_experiment_variants WHERE variant_ref=:ref"), {"ref": variant_ref}).first()
        # The Variant must exist and stay internally consistent, but it does
        # not have to belong to the Bundle draft's Baseline: run-only
        # executions may carry their own real method attribution.
        if (definition is None
                or canonical_hash(json.loads(definition.recipe_json)) != definition.recipe_hash):
            raise OwnerConflict("target_formal_variant_definition_invalid")
        reused = bool(run.get("variant_run_ref"))
        run_ref = run.get("variant_run_ref") or _ref("variant_run", completion.completion_ref, run["run_key"])
        at = completion.accepted_at
        if reused:
            row = connection.execute(text("SELECT r.*,b.inputs_json,b.inputs_hash,b.receipt_ref,b.receipt_hash,"
                "b.subject_kind,b.subject_ref,b.binding_ref FROM rg_variant_runs r JOIN rg_experiment_input_bindings b "
                "ON b.binding_ref=r.input_binding_ref WHERE r.variant_run_ref=:ref"), {"ref": run_ref}).mappings().first()
            if row is None or row["variant_ref"] != variant_ref or row["status"] != "executed":
                raise OwnerConflict("target_formal_reused_run_invalid")
            original = _accepted_experiment_input_binding(SimpleNamespace(**row))
            if original.subject_kind != "variant_run" or original.subject_ref != run_ref:
                raise OwnerConflict("target_formal_reused_run_invalid")
            if "input_refs" in run and run["input_refs"] != original.inputs.get("input_refs"):
                raise OwnerConflict("target_formal_reused_run_input_conflict")
            if (run.get('implementation_paths') is not None or run.get('local_inputs')
                    or run.get('implementation_revision_ref', original.inputs.get('implementation_revision_ref'))
                    != original.inputs.get('implementation_revision_ref')):
                raise OwnerConflict("target_formal_reused_run_input_conflict")
            bound_inputs = original.inputs
        else:
            binding_ref = _ref("variant_input", run_ref)
            recorded = connection.execute(text(
                "SELECT inputs_json FROM rg_experiment_input_bindings WHERE binding_ref=:ref"),
                {"ref": binding_ref}).scalar_one_or_none()
            # Reading historical executions must reproduce their exact input
            # receipt, including the original selection semantics.
            legacy_input_selection = (recorded is not None
                                      and "input_selection_recorded" not in json.loads(recorded))
            inputs = _source_inputs(completion, manifest, target, authority, run,
                source_owner=source_owner, legacy_input_selection=legacy_input_selection)
            _ensure_input(ensure, binding_ref, "variant_run", run_ref, inputs, at)
            ensure("rg_variant_runs", "variant_run_ref", {
                "variant_run_ref": run_ref, "variant_ref": variant_ref, "input_binding_ref": binding_ref,
                "implementation_revision_ref": inputs["implementation_revision_ref"],
                "status": "executed", "created_at": at, "updated_at": at,
            })
            bound_inputs = inputs
        association_ref = _ref("root_unassessed_run", completion.completion_ref, run["run_key"])
        prior = connection.execute(text('SELECT checkpoint_roles_json FROM rg_target_root_unassessed_runs '
            'WHERE association_ref=:ref'), {'ref': association_ref}).first()
        frozen_refs = [row['role_ref'] for row in json.loads(prior.checkpoint_roles_json)] if prior else None
        checkpoint_paths = run.get("checkpoint_paths")
        if checkpoint_paths is None and prior is not None and not reused:
            checkpoint_paths = [record["declared_relative_path"]
                                for record in json.loads(prior.checkpoint_roles_json)]
        checkpoints = _register_run_checkpoints(connection, ensure=ensure,
            item={"variant_run_ref": run_ref, "reuse_variant_run": reused,
                  "checkpoint_paths": checkpoint_paths,
                  "checkpoint_role_refs": run.get("checkpoint_role_refs"),
                  "checkpoint_version_refs": run.get("checkpoint_version_refs"),
                  "frozen_checkpoint_role_refs": frozen_refs}, entries=entries, accepted_at=at,
            default_paths=checkpoint_defaults)
        if not reused:
            actual_roles = connection.execute(text("SELECT role_ref FROM rg_experiment_asset_roles WHERE "
                "subject_kind='variant_run' AND subject_ref=:ref AND role='checkpoint_artifact' ORDER BY ordinal,accepted_at,role_ref"),
                {"ref": run_ref}).scalars().all()
            adjusted = {row[0] for row in connection.execute(text(
                "SELECT role_ref FROM rg_experiment_asset_role_adjustments"))}
            # Roles whose current attribution was later corrected by an Owner
            # adjustment no longer witness this original checkpoint selection.
            if ([ref for ref in actual_roles if ref not in adjusted]
                    != [item["role_ref"] for item in checkpoints
                        if item["role_ref"] not in adjusted]):
                raise OwnerConflict("target_unassessed_execution_integrity_invalid")
        row = connection.execute(text("SELECT * FROM rg_variant_runs WHERE variant_run_ref=:ref"),
                                 {"ref": run_ref}).mappings().one()
        association_ref = _ref("root_unassessed_run", completion.completion_ref, run["run_key"])
        ensure("rg_target_root_unassessed_runs", "association_ref", {
            "association_ref": association_ref, "target_ref": target.target_ref,
            "completion_ref": completion.completion_ref, "manifest_ref": manifest.manifest_ref,
            "authority_ref": authority.authority_ref, "run_key": run["run_key"],
            "variant_run_ref": run_ref, "input_binding_ref": row["input_binding_ref"],
            "input_binding_hash": canonical_hash(bound_inputs),
            "checkpoint_roles_json": canonical_json(checkpoints), "checkpoint_roles_hash": canonical_hash(checkpoints),
        })
        run_artifacts = [
            dict(asset_row)
            for asset_row in connection.execute(
                text(
                    "SELECT role_ref,role,ordinal,accepted_at,asset_ref,version_ref,content_hash,manifest_hash "
                    "FROM rg_experiment_asset_roles WHERE subject_kind='variant_run' AND subject_ref=:ref "
                    "ORDER BY role,ordinal,accepted_at,role_ref"
                ),
                {"ref": run_ref},
            ).mappings()
        ]
        records.append({"run_key": run["run_key"], "variant_run_ref": run_ref,
            "attempt_key": None, "measurement_ref": None,
            "evaluation_attempt_ref": None, "metric_result_ref": None, "target_commit_ref": None,
            "variant_run": {**dict(row), "inputs": bound_inputs}, "evaluation_attempt": None, "metric_result": None,
            "completion_ref": completion.completion_ref, "manifest_ref": manifest.manifest_ref,
            "association_ref": association_ref,
            "checkpoint_roles": checkpoints,
            "run_artifacts": run_artifacts,
            "evaluation_artifacts": []})
    return records


def query_unassessed_runs(owner, target_ref):
    """Revalidate original issuer objects and native bindings, including old generations."""
    from meta_research.owners.research_graph import _accepted_experiment_input_binding

    with owner._database.read() as connection:
        rows = connection.execute(text("SELECT a.*,b.inputs_json,b.inputs_hash,b.subject_kind,b.subject_ref,"
            "b.binding_ref,b.receipt_ref,b.receipt_hash FROM rg_target_root_unassessed_runs a "
            "JOIN rg_experiment_input_bindings b ON b.binding_ref=a.input_binding_ref "
            "WHERE a.target_ref=:target ORDER BY a.completion_ref,a.run_key"),
            {"target": target_ref}).mappings().all()
    sources = {}
    for row in rows:
        proof = _accepted_experiment_input_binding(SimpleNamespace(**row))
        if (proof.subject_kind != "variant_run" or proof.subject_ref != row["variant_run_ref"]
                or proof.inputs_hash != row["input_binding_hash"]):
            raise OwnerConflict("target_unassessed_execution_integrity_invalid")
        _verify_original_binding_source(owner, proof, row["variant_run_ref"])
        sources[row["manifest_ref"]] = row["completion_ref"]
    records = []
    for manifest_ref, completion_ref in sources.items():
        manifest = owner._target_root_manifest_reader.query(manifest_ref)
        completion = owner._target_root_completion_reader.query_completion_by_ref(completion_ref)
        if (manifest is None or completion is None or manifest.completion_ref != completion_ref
                or manifest.target_ref != target_ref or completion.handle.target_ref != target_ref):
            raise OwnerConflict("target_unassessed_execution_integrity_invalid")
        target, authority, _, _ = owner._target_root_domain_context(completion=completion,
            manifest=manifest, result_document=manifest.result_document)
        runs = _unassessed_inventory(manifest.result_document.as_dict())
        if runs is None:
            raise OwnerConflict("target_unassessed_execution_integrity_invalid")
        with owner._database.read() as connection:
            records.extend(_verify_runs(connection, completion=completion, manifest=manifest,
                target=target, authority=authority, runs=runs, source_owner=owner))
    if {record["association_ref"] for record in records} != {row["association_ref"] for row in rows}:
        raise OwnerConflict("target_unassessed_execution_integrity_invalid")
    return tuple({record["variant_run_ref"]: record for record in records}.values())
