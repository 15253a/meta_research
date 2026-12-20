"""Model view for an authorized new Bundle batch; acquisition stays with the host."""
from __future__ import annotations

from copy import deepcopy

from meta_research.owners.common import canonical_hash


_EXCLUDED_RUNTIME_KEYS = frozenset({
    "run_ref", "attempt_ref", "fence_ref", "root_session_ref",
    "runtime_binding_hash", "provider_feedback",
})
_SEMANTIC_FIELDS = frozenset({
    "experiment_key", "goal", "characteristics", "boundary_constraints", "semantic_delta",
})


def _brief_plan_bindings(plan, completion):
    briefs = plan.get("work_briefs")
    experiments = completion.get("experiments")
    if not isinstance(briefs, list) or not isinstance(experiments, list):
        return None
    semantics = {}
    for experiment in experiments:
        if not isinstance(experiment, dict):
            return None
        semantic = experiment.get("semantic_inputs")
        normalized = experiment.get("brief")
        if not isinstance(semantic, dict) or not isinstance(normalized, dict):
            return None
        key = semantic.get("experiment_key")
        if (not isinstance(key, str) or key in semantics
                or normalized.get("experiment_key") != key):
            return None
        semantics[key] = semantic
    bindings = []
    seen = set()
    for brief in briefs:
        if not isinstance(brief, dict):
            return None
        key = brief.get("key")
        if (not isinstance(key, str) or key in seen
                or "goal" not in brief or "design_and_constraints" not in brief):
            return None
        projected = {
            "experiment_key": key,
            "goal": brief["goal"],
            "characteristics": brief["design_and_constraints"],
            "boundary_constraints": brief["design_and_constraints"],
            "semantic_delta": brief["design_and_constraints"],
        }
        if semantics.get(key) != projected:
            return None
        seen.add(key)
        bindings.append({
            "experiment_key": key,
            "obligation_keys": deepcopy(brief.get("obligation_keys", [])),
            "idea_refs": deepcopy(brief.get("idea_refs", [])),
        })
    return bindings if seen == set(semantics) else None




_READ_OP = "research_memory.stage_context.read"
_LIMIT = 16384


def target_reading_record(record):
    value = deepcopy(record)
    spec = value.get("spec")
    if isinstance(spec, dict) and value.get("candidate") == spec.get("candidate"):
        value.pop("candidate", None)
    return value


def bundle_record_hash(record, field):
    value = target_reading_record(record) if field == "current_targets" else record
    if field == "current_targets":
        value = {name: content for name, content in value.items() if name not in {
            "dispatch_allowed", "human_request_ref", "human_request_status", "human_request_command",
        }}
    return canonical_hash(value)


def continued_target_record(record):
    value = {name: deepcopy(content) for name, content in record.items()
             if name not in {"spec", "candidate", "spec_hash", "receipt"}
             and not name.endswith(("_receipt", "_receipt_ref", "_hash", "_hashes"))}
    candidate = record.get("spec", {}).get("candidate", record.get("candidate", {}))
    if isinstance(candidate, dict):
        value["accepted_candidate"] = {name: deepcopy(candidate[name]) for name in (
            "local_label", "experiment_keys",
        ) if name in candidate}
    return value


def continued_target_commit_record(record):
    from meta_research.target_result_summary import compact_target_commit_card

    return compact_target_commit_card(record)


def continue_batch_reading_context(view, delivered):
    value = deepcopy(view)
    retained = value.get("retained_body_reasons")
    for field, key in (("current_targets", "target_ref"), ("target_commits", "commit_ref")):
        index_entries = value.get("responsibility_index", {}).get(field, ())
        readers = {entry[key] for entry in index_entries
                   if entry.get("reader") is not None}
        records = value.get(field, ())
        counts = {}
        for record in records:
            counts[record[key]] = counts.get(record[key], 0) + 1
        previous, current = [], []
        for record in records:
            known = (record[key] in readers and counts[record[key]] == 1
                     and bundle_record_hash(record, field) in delivered.get(field, ()))
            (previous if known else current).append(record)
        if not previous:
            continue
        folded_refs = {record[key] for record in previous}
        if field == "current_targets":
            value[field] = current
            value["known_current_targets"] = [continued_target_record(record) for record in previous]
        else:
            compact_cards = [continued_target_commit_record(record) for record in previous]
            if current:
                value[field] = current
                existing_known = list(value.get("known_target_commits", ()))
                seen_known = {item.get(key) for item in existing_known if isinstance(item, dict)}
                value["known_target_commits"] = existing_known + [
                    card for card in compact_cards if card.get(key) not in seen_known
                ]
            else:
                # Retry / continuation with no newly arrived commits: keep compact
                # noise-free Target outcome cards directly on target_commits instead
                # of collapsing target_commits to an empty [].
                value[field] = compact_cards
            value.pop("known_target_commit_refs", None)
        for entry in index_entries:
            if entry.get(key) in folded_refs:
                if field == "target_commits":
                    entry["body_reason"] = "compact_summary_retained"
                else:
                    entry.pop("body_reason", None)
        if isinstance(retained, list):
            retained = [
                item for item in retained
                if not (isinstance(item, dict) and item.get("field") == field and item.get(key) in folded_refs)
            ]
    if isinstance(retained, list):
        value["retained_body_reasons"] = retained
    return value


def _full_reading_view(prompt_context):
    return {name: value for name, value in prompt_context.items()
            if name not in _EXCLUDED_RUNTIME_KEYS}

def _plan_verified(request, prompt_context, verified_plan_reader):
    if not isinstance(verified_plan_reader, dict):
        return False
    reader = verified_plan_reader
    expected_arguments = {
        "context_pack_ref": request.context_pack_ref,
        "source": "context_pack",
        "path": ["accepted_formal_plan_binding", "plan_document"],
        "offset": 0,
        "limit": _LIMIT,
    }
    expected_identity = {
        "operation": _READ_OP,
        "context_pack_ref": request.context_pack_ref,
        "context_pack_hash": request.context_pack_hash,
        "formal_plan_ref": request.formal_plan_ref,
        "plan_hash": canonical_hash(request.plan_document),
        "native_session_ref": request.native_session_ref,
    }
    return (reader.get("arguments") == expected_arguments
            and all(reader.get(key) == value for key, value in expected_identity.items())
            and prompt_context.get("formal_plan") == request.plan_document)


def _exact_source(reader, request, source, source_ref, document, *, path=(), selected=None):
    document_hash = canonical_hash(document)
    expected = {"context_pack_ref": request.context_pack_ref, "source": source,
        "source_ref": source_ref, "version_ref": document_hash,
        "path": list(path), "offset": 0, "limit": _LIMIT}
    return (isinstance(reader, dict) and reader.get("semantic_operation_id") == _READ_OP
            and reader.get("arguments") == expected
            and reader.get("content_hash") == (document_hash if selected is None else canonical_hash(selected)))


def partition_batch_records(records, baseline_records, readers, *, key):
    if key not in ("target_ref", "commit_ref"):
        raise ValueError("key must be 'target_ref' or 'commit_ref'")
    readers = readers or {}
    base = [] if baseline_records is None else list(baseline_records)
    base_counts, base_hashes = {}, {}
    for rec in base:
        base_counts[rec.get(key)] = base_counts.get(rec.get(key), 0) + 1
        base_hashes.setdefault(rec.get(key), set()).add(canonical_hash(rec))
    cur_counts = {}
    for rec in records:
        cur_counts[rec.get(key)] = cur_counts.get(rec.get(key), 0) + 1
    bodies, index, retained = [], [], []
    for rec in records:
        ref, digest = rec.get(key), canonical_hash(rec)
        reader = readers.get(ref)
        matched = reader if reader is not None and reader.get("content_hash") == digest else None
        entry = {key: ref, "content_hash": digest}
        for field in ("status", "state"):
            if field in rec: entry[field] = deepcopy(rec[field])
        entry["reader"] = deepcopy(matched)
        index.append(entry)
        old = digest in base_hashes.get(ref, ())
        reason = None
        if old:
            if cur_counts[ref] > 1: reason = "duplicate_current_ref"
            elif base_counts.get(ref, 0) > 1: reason = "duplicate_baseline_ref"
            elif reader is None: reason = "missing_reader"
            elif matched is None: reason = "reader_content_hash_mismatch"
        if reason is not None:
            retained.append({key: ref, "content_hash": digest, "reason": reason})
        if not old or reason is not None:
            bodies.append(deepcopy(rec))
    return bodies, index, retained


def render_delta_batch_reading_context(request, prompt_context, *, verified_plan_reader=None,
                                       verified_source_readers=None, verified_delivery_baseline=None):
    full = _full_reading_view(prompt_context)
    plan_verified = _plan_verified(request, prompt_context, verified_plan_reader)
    if (not request.native_session_ref or request.native_replacement_context is not None
            or (not plan_verified and not verified_source_readers)):
        return deepcopy(full)
    completion = request.initial_target_plan.get("completion_contract")
    if not isinstance(completion, dict) or _brief_plan_bindings(request.plan_document, completion) is None:
        return deepcopy(full)
    omitted = {"cycle_position", "current_targets", "target_commits"}
    if plan_verified:
        omitted.add("formal_plan")
    view = deepcopy({name: value for name, value in full.items() if name not in omitted})
    readers = verified_source_readers or {}
    completion_reader = readers.get("completion_contract")
    retained = []
    if plan_verified:
        view["formal_plan_reader"] = {
            "semantic_operation_id": _READ_OP, "arguments": deepcopy(verified_plan_reader["arguments"]),
            "content_hash": verified_plan_reader["plan_hash"], "formal_plan_ref": request.formal_plan_ref,
            "context_pack_hash": request.context_pack_hash}
    else:
        retained.append({"field": "formal_plan", "reason": "exact_reader_unavailable"})
    if _exact_source(completion_reader, request, "bundle_initial_target_plan", request.graph_ref,
                     request.initial_target_plan, path=("completion_contract",), selected=completion):
        view["completion_contract_reader"] = deepcopy(completion_reader)
    else:
        view["completion_contract_reconstruction"] = {
            "schema_ref": completion["schema_ref"], "plan_document_hash": completion["plan_document_hash"],
            "reason": "exact_reader_unavailable",
            "instructions": "For each responsibility_index experiment, use formal_plan or formal_plan_reader for the matching exact experiment_brief. "
                "semantic_inputs uses experiment_key, goal, characteristics, boundary_constraints, semantic_delta. "
                "The completion brief uses the indexed keys plus that same semantic_delta."}
    baseline = verified_delivery_baseline
    view["delivery_basis"] = (None if baseline is None else
        {key: deepcopy(baseline[key]) for key in ("operation_name", "invocation_hash", "prompt_hash", "base_generation")})
    indexes = {}
    commit_refs = {}
    for commit in request.target_commits:
        commit_refs.setdefault(commit["target_ref"], []).append(commit["commit_ref"])
    for field, key, source in (("current_targets", "target_ref", "bundle_target"),
                                ("target_commits", "commit_ref", "bundle_target_commit")):
        previous = None if baseline is None else baseline[field]
        current = full[field]
        exact_readers = {item[key]: readers.get(field, {}).get(item[key]) for item in current
            if _exact_source(readers.get(field, {}).get(item[key]), request, source, item[key], item)}
        shown, index, exceptions = partition_batch_records(current, previous, exact_readers, key=key)
        retained.extend({"field": field, **item} for item in exceptions)
        current_refs = {item[key] for item in current}
        shown_refs = {item[key] for item in shown}
        for item, entry in zip(current, index):
            ref = item[key]
            if ref in shown_refs:
                entry["body_reason"] = "initial_batch_full_body" if baseline is None else "new_or_changed_or_reader_unavailable"
                if baseline is None:
                    retained.append({"field": field, key: ref, "reason": "initial_batch_full_body"})
            if field == "current_targets":
                candidate = item["spec"]["candidate"]
                entry.update({name: deepcopy(candidate[name]) for name in (
                    "local_label", "experiment_keys") if name in candidate})
                entry["dependency_refs"] = deepcopy(item.get("dependency_refs", []))
                entry["accepted_commit_refs"] = list(commit_refs.get(ref, ()))
            else:
                entry["target_ref"] = item["target_ref"]
                if "result_disposition" in item:
                    entry["result_disposition"] = deepcopy(item["result_disposition"])
        if field == "target_commits" and baseline is not None:
            omitted_items = [item for item in current if item[key] not in shown_refs]
            if omitted_items:
                if shown:
                    omitted_summaries = [
                        continued_target_commit_record(item)
                        for item in omitted_items
                        if isinstance(item.get("result_summary"), dict)
                    ]
                    if omitted_summaries:
                        view["known_target_commits"] = omitted_summaries
                else:
                    shown = [continued_target_commit_record(item) for item in omitted_items]
        view[field] = shown
        indexes[field] = index
        if baseline is not None:
            indexes[field + "_removed_refs"] = sorted({item[key] for item in previous} - current_refs)
    obligations = request.plan_document.get("obligations", [])
    briefs = request.plan_document.get("work_briefs", [])
    view["responsibility_index"] = {
        "completion_contract_hash": canonical_hash(completion),
        "coverage": [
            {
                "obligation_key": item.get("key"),
                "disposition": item.get("status"),
                "experiment_keys": [
                    brief["key"]
                    for brief in briefs
                    if isinstance(brief, dict) and item.get("key") in brief.get("obligation_keys", [])
                ],
            }
            for item in obligations
            if isinstance(item, dict)
        ],
        "gap_keys": deepcopy(request.plan_document.get("gap_set", [])),
        "experiments": [{"experiment_key": deepcopy(item["brief"]["experiment_key"])}
            for item in completion["experiments"]],
        **indexes}
    view["retained_body_reasons"] = retained
    return view
