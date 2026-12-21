"""Exact current scientific inputs with bounded optional discovery views.

The source objects remain immutable. Optional projections distinguish previews
and omitted regions; the authenticated reader can return their exact bytes.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import logging
from collections import OrderedDict
from threading import RLock
from typing import Any

CATALOG_LIMIT = 32
CATALOG_MAX_BYTES = 24 * 1024
HISTORY_LIMIT = 12
LITERATURE_LIMIT = 24
CONTEXT_VIEW_MAX_BYTES = 64 * 1024
LOGGER = logging.getLogger(__name__)
STAGE_CONTEXT_DELIVERY_GUIDANCE = (
    "section_delivery=complete 的 section 与 required_material 是完整、准确的 Owner 冻结正文，"
    "其中当前科学输入、合同与 notes 可直接用于本次研究判断。"
    "section_delivery=preview 或 omitted 仅标注可选发现视图的裁剪或省略；"
    "需要这些缺省部分时，按对应精确 reader 补取，不能把预览当作完整原文。\n"
)
_STAGE_SCIENTIFIC_INPUTS = {
    "idea": frozenset({"prior_accepted_bindings", "goal_revision_ref", "quest_goal_revision"}),
    "plan": frozenset({"prior_accepted_bindings", "goal_revision_ref", "quest_goal_revision"}),  # The adapter supplies the exact IdeaSet once.
    "bundle": frozenset({"accepted_formal_plan_binding", "goal_revision_ref", "quest_goal_revision"}),
    "reasoning": frozenset({
        "prior_accepted_bindings",
        "plan_evidence_input",
    }),
}
_REQUIRED_CURRENT_MATERIAL = frozenset({
    "execution_contract", "measurement_contract", "selected_input_manifest",
    "frozen_input_manifest",
})


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def bounded_text(value: object, max_bytes: int = 1024) -> dict[str, object]:
    text = value if isinstance(value, str) else _json(value)
    raw = text.encode("utf-8")
    return {"text": raw[:max_bytes].decode("utf-8", errors="ignore"),
            "source_utf8_bytes": len(raw), "truncated": len(raw) > max_bytes}


def bounded_list(values: list | tuple, *, limit: int = CATALOG_LIMIT,
                 max_bytes: int = CATALOG_MAX_BYTES,
                 reader: dict | None = None) -> dict[str, object]:
    items: list[object] = []
    used = 2
    for value in values[:limit]:
        cost = len(_json(value).encode("utf-8")) + (1 if items else 0)
        if used + cost > max_bytes:
            break
        items.append(value)
        used += cost
    return {"items": items, "total_count": len(values), "shown_count": len(items),
            "truncated": len(items) < len(values),
            "next_item_index": len(items) if len(items) < len(values) else None,
            "offset_unit": "utf8_bytes",
            "reader": reader}


def scientific_handoff(outcome: dict, *, source_ref: str,
                       next_action: object = None) -> dict[str, object]:
    """A small research excerpt, explicitly distinct from the exact outcome."""
    return {"schema_ref": "meta-research/scientific-handoff-summary/v2",
            "summary_only": True, "source_ref": source_ref,
            "essence": bounded_text(outcome.get("essence"), 2048),
            "big_picture": bounded_text(outcome.get("big_picture"), 2048),
            "key_findings": bounded_text(outcome.get("key_findings", []), 2048),
            "cruxes": bounded_text(outcome.get("cruxes", []), 2048),
            "reframing": bounded_text(outcome.get("reframing"), 1024),
            "question_impacts": bounded_text(outcome.get("question_impacts", []), 2048),
            "next_action": bounded_text(next_action, 2048)}


def evidence_discovery_summary(
    spec: dict,
    metric_result: dict | None,
    result: dict,
    *,
    target_summary: dict[str, object] | None = None,
) -> dict[str, object]:
    metrics = metric_result.get("metrics", {}) if metric_result is not None else {}
    metrics = metrics if isinstance(metrics, dict) else {}
    inputs = spec.get("semantic_inputs", [])
    purpose = [item.get("goal") for item in inputs if isinstance(item, dict)]
    result = result if isinstance(result, dict) else {}
    if isinstance(result.get("content"), dict):
        result = result["content"]
    claim = result.get("claim") or result.get("qualification_verdict") or result.get("baseline_matrix_verdict")
    result_summary = result.get("summary") or result.get("observations")
    metric_keys = list(metrics)
    if not metric_keys and isinstance(target_summary, dict):
        seen_keys: list[str] = []
        for run in target_summary.get("formal_runs", ()):
            if isinstance(run, dict) and isinstance(run.get("metrics"), dict):
                for key in run["metrics"]:
                    if key not in seen_keys:
                        seen_keys.append(key)
        metric_keys = seen_keys
    summary_doc: dict[str, object] = {
        "schema_ref": "meta-research/evidence-discovery-summary/v1",
        "summary_only": True,
        "purpose": bounded_text(purpose, 512),
        **({"claim": bounded_text(claim, 512)} if claim is not None else {}),
        **({"result_summary": bounded_text(result_summary, 512)}
           if result_summary is not None else {}),
        "support_boundary": bounded_text(result.get("limitations", []), 512),
        "metric_names": [bounded_text(key, 80)["text"] for key in metric_keys[:12]],
        "metric_count": len(metric_keys),
    }
    if isinstance(target_summary, dict):
        if target_summary.get("formal_runs"):
            summary_doc["formal_runs"] = deepcopy(target_summary["formal_runs"])
            summary_doc["formal_runs_total"] = target_summary.get(
                "formal_runs_total", len(target_summary["formal_runs"])
            )
            summary_doc["formal_runs_truncated"] = bool(target_summary.get("formal_runs_truncated"))
        if target_summary.get("notes"):
            summary_doc["notes"] = target_summary["notes"]
        if target_summary.get("research_notes"):
            summary_doc["research_notes"] = deepcopy(target_summary["research_notes"])
        candidates = target_summary.get("candidates")
        if isinstance(candidates, dict) and any(
            (candidates.get("counts") or {}).get(k, 0) > 0
            for k in ("datasets", "environments", "literature")
        ):
            summary_doc["candidates"] = deepcopy(candidates)
    return summary_doc


def literature_reference(binding: dict | None) -> dict | None:
    if binding is None:
        return None
    if "records" not in binding:
        return dict(binding)
    records = binding["records"]
    return {**{k: v for k, v in binding.items() if k != "records"},
            "kind": "QuestionLiteratureReference",
            "records_hash": hashlib.sha256(_json(records).encode()).hexdigest(),
            "record_count": len(records),
            "records_preview": bounded_list(records, limit=LITERATURE_LIMIT,
                max_bytes=4096, reader={"operation_id": "research_memory.stage_context.read",
                                        "arguments": {"source": "literature_records"}})}


def _frozen_goal_text(context_pack: dict) -> str | None:
    qgr = context_pack.get("quest_goal_revision")
    if not isinstance(qgr, dict):
        research = context_pack.get("research_context")
        if isinstance(research, dict):
            qgr = research.get("quest_goal_revision")
    if not isinstance(qgr, dict):
        return None
    goal = qgr.get("goal")
    if not isinstance(goal, dict):
        return None
    for key in ("goal", "statement"):
        value = goal.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


_READER_KEYS = frozenset({
    "reader", "next_reader", "exact_reader", "deepfetch_reader", "readers", "arguments", "args",
})
_SCIENTIFIC_PAYLOAD_KEYS = frozenset({
    "metrics", "metric_values", "formal_runs", "result_summary",
})
_INTERNAL_PROOF_EXACT_KEYS = frozenset({
    "schema_ref",
    "payload_hash",
    "content_hash",
    "records_hash",
    "draft_hash",
    "transition_hash",
    "basis_hash",
    "resource_envelope_hash",
    "plan_document_hash",
    "answer_contract_hash",
    "closure_hash",
    "outcome_hash",
    "guidance_hash",
    "references_hash",
    "manifest_hash",
    "evidence_catalog_entry_hash",
    "evidence_use_hashes",
    "context_pack_hash",
    "target_spec_hash",
    "notes_source_hash",
    "input_binding_hash",
    "runtime_binding_hash",
    "tree_hash",
    "snapshot_hash",
    "metrics_hash",
    "required_metrics_hash",
    "execution_result_hash",
    "source_bytes_sha256",
    "asset_content_hash",
    "asset_manifest_hash",
    "eligibility_token_ref",
})


def _is_hex64(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in value)


def _is_reader_descriptor(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    has_op = any(k in value for k in ("operation", "operation_id", "semantic_operation_id"))
    has_args = any(k in value for k in ("arguments", "args", "context_pack_ref", "source_ref", "basis_ref"))
    return has_op and has_args


def _is_internal_proof_key(key: str, *, path: tuple[str | int, ...] | list[str | int] = ()) -> bool:
    if any(seg in _SCIENTIFIC_PAYLOAD_KEYS for seg in path):
        return False
    return (
        key == "receipt"
        or key.endswith(("_receipt", "_receipt_ref", "_receipt_hash"))
        or key in _INTERNAL_PROOF_EXACT_KEYS
    )


def _denoise_presentation_value(
    value: object,
    *,
    path: tuple[str | int, ...] = (),
    context_pack_ref: str | None = None,
) -> object:
    """Strip pure internal multi-Owner receipt/hash noise for model presentation without mutating source.

    NEVER strips inside reader descriptors or `reader.arguments`.
    """
    if isinstance(value, list):
        return [
            _denoise_presentation_value(item, path=(*path, idx), context_pack_ref=context_pack_ref)
            for idx, item in enumerate(value)
        ]
    if not isinstance(value, dict):
        return value
    if _is_reader_descriptor(value):
        copied = deepcopy(value)
        if context_pack_ref is not None:
            if (
                copied.get("operation_id") == "research_memory.stage_context.read"
                and isinstance(copied.get("arguments"), dict)
                and copied["arguments"].get("source") == "literature_records"
                and "context_pack_ref" not in copied["arguments"]
            ):
                copied["arguments"]["context_pack_ref"] = context_pack_ref
            elif (
                copied.get("operation") == "research_memory.stage_context.read"
                and copied.get("source") == "literature_records"
                and "context_pack_ref" not in copied
            ):
                copied["context_pack_ref"] = context_pack_ref
        return copied
    result: dict[str, object] = {}
    in_records_preview = any(seg in {"records_preview", "records"} for seg in path)
    if (
        path == ("creation_basis",)
        and isinstance(value.get("basis_ref"), str)
        and "reader" not in value
    ):
        result["reader"] = {
            "operation_id": "research_memory.creation_basis.read",
            "arguments": {
                "basis_ref": value["basis_ref"],
                "view": "understanding",
            },
        }
    for key, item in value.items():
        if key in _READER_KEYS or key.endswith(("_reader", "_readers")):
            copied = deepcopy(item)
            if context_pack_ref is not None and isinstance(copied, dict):
                if (
                    copied.get("operation_id") == "research_memory.stage_context.read"
                    and isinstance(copied.get("arguments"), dict)
                    and copied["arguments"].get("source") == "literature_records"
                    and "context_pack_ref" not in copied["arguments"]
                ):
                    copied["arguments"]["context_pack_ref"] = context_pack_ref
                elif (
                    copied.get("operation") == "research_memory.stage_context.read"
                    and copied.get("source") == "literature_records"
                    and "context_pack_ref" not in copied
                ):
                    copied["context_pack_ref"] = context_pack_ref
            result[key] = copied
            continue
        if _is_internal_proof_key(key, path=path):
            continue
        if in_records_preview and key == "evidence_basis_ref" and _is_hex64(item):
            continue
        result[key] = _denoise_presentation_value(
            item, path=(*path, key), context_pack_ref=context_pack_ref
        )
    return result


def stage_context_view(stage: str, context_pack: dict, *, context_pack_ref: str,
                       context_pack_hash: str, _observe: bool = True,
                       extra_required_material: dict[str, object] | None = None,
                       rg_overview: dict[str, object] | None = None,
                       target_result_summaries: dict[str, dict[str, object]] | None = None) -> dict[str, object]:
    """Deliver exact current science and label each optional section's completeness."""
    previewed_sections: set[str] = set()
    summaries_by_commit = target_result_summaries or {}

    def mark_preview(path: list[str | int]) -> None:
        if path:
            previewed_sections.add(str(path[0]))

    def reader(path: list[str | int]) -> dict:
        return {
            "operation_id": "research_memory.stage_context.read",
            "arguments": {
                "context_pack_ref": context_pack_ref,
                "source": "context_pack",
                "path": [str(key) for key in path],
                "offset": 0,
                "limit": 8192,
            },
        }

    def preview(value: object, path: list[str | int], depth: int = 0) -> object:
        if path == ["quest_goal_revision"] or (
            stage == "reasoning" and path == ["research_context", "quest_goal_revision"]
        ):
            # Current direction is scientific input, even when its frozen
            # source sits alongside optional graph history. Keep one complete
            # copy outside both the field and aggregate preview budgets.
            required_material["quest_goal_revision"] = value
            mark_preview(path)
            return {"provided_as": "required_material.quest_goal_revision",
                    "reader": reader(path)}
        if isinstance(value, str):
            if len(value.encode()) > 2048:
                mark_preview(path)
                return {**bounded_text(value, 2048), "reader": reader(path)}
            return value
        if isinstance(value, list):
            limit = LITERATURE_LIMIT if path and (path[-1] == "records" or path[-2:] == ["records_preview", "items"]) else HISTORY_LIMIT
            transformed = [preview(item, path + [i], depth + 1)
                           for i, item in enumerate(value[:limit])]
            page = bounded_list(transformed, limit=limit, max_bytes=8192, reader=reader(path))
            if page["shown_count"] == len(value):
                # Complete small lists need no page wrapper; nested omissions
                # still carry their own exact reader and truncation marker.
                return transformed
            page.update(total_count=len(value), truncated=True,
                        next_item_index=page["shown_count"], offset_unit="utf8_bytes")
            mark_preview(path)
            return page
        if isinstance(value, dict):
            if _is_reader_descriptor(value):
                copied = deepcopy(value)
                if (
                    copied.get("operation_id") == "research_memory.stage_context.read"
                    and isinstance(copied.get("arguments"), dict)
                    and copied["arguments"].get("source") == "literature_records"
                    and "context_pack_ref" not in copied["arguments"]
                ):
                    copied["arguments"]["context_pack_ref"] = context_pack_ref
                elif (
                    copied.get("operation") == "research_memory.stage_context.read"
                    and copied.get("source") == "literature_records"
                    and "context_pack_ref" not in copied
                ):
                    copied["context_pack_ref"] = context_pack_ref
                return copied
            if depth >= 6:
                mark_preview(path)
                return {"summary_only": True, "field_names": list(value)[:16],
                        "field_count": len(value), "reader": reader(path)}
            result = {}
            in_records_preview = any(seg in {"records_preview", "records"} for seg in path)
            if (
                path == ["creation_basis"]
                and isinstance(value.get("basis_ref"), str)
                and "reader" not in value
            ):
                result["reader"] = {
                    "operation_id": "research_memory.creation_basis.read",
                    "arguments": {
                        "basis_ref": value["basis_ref"],
                        "view": "understanding",
                    },
                }
            for key, item in value.items():
                # Proofs stay exact in the Owner object. Agents can read them
                # on demand; repeating large receipt trees is not research.
                if key in {"target_spec", "result_schema", "measurement_authority"}:
                    mark_preview(path)
                    result[key] = {"summary_only": True, "reader": reader(path + [key])}
                elif stage == "plan" and key == "idea_set":
                    mark_preview(path)
                    result[key] = {"provided_as": "accepted_idea_set", "reader": reader(path + [key])}
                elif key in _READER_KEYS or key.endswith(("_reader", "_readers")):
                    copied = deepcopy(item)
                    if isinstance(copied, dict):
                        if (
                            copied.get("operation_id") == "research_memory.stage_context.read"
                            and isinstance(copied.get("arguments"), dict)
                            and copied["arguments"].get("source") == "literature_records"
                            and "context_pack_ref" not in copied["arguments"]
                        ):
                            copied["arguments"]["context_pack_ref"] = context_pack_ref
                        elif (
                            copied.get("operation") == "research_memory.stage_context.read"
                            and copied.get("source") == "literature_records"
                            and "context_pack_ref" not in copied
                        ):
                            copied["context_pack_ref"] = context_pack_ref
                    result[key] = copied
                elif _is_internal_proof_key(key, path=path):
                    continue
                elif in_records_preview and key == "evidence_basis_ref" and _is_hex64(item):
                    continue
                else:
                    result[key] = preview(item, path + [key], depth + 1)
            commit_ref = value.get("target_commit_ref")
            if (
                isinstance(commit_ref, str)
                and commit_ref in summaries_by_commit
                and any(
                    seg in {"accepted_measurement_closures", "accepted_target_commit_closures"}
                    for seg in path
                )
            ):
                result["result_summary"] = deepcopy(summaries_by_commit[commit_ref])
            return result
        return value

    sections = {}
    required_material = dict(extra_required_material) if extra_required_material else {}
    frozen_goal = _frozen_goal_text(context_pack)
    scientific_inputs = _STAGE_SCIENTIFIC_INPUTS.get(stage, frozenset()) | {"cycle_position"}
    for name, value in context_pack.items():
        if name == "schema_ref":
            continue
        if name in _REQUIRED_CURRENT_MATERIAL:
            required_material[name] = value
            continue
        if name == "cycle_position" and isinstance(value, dict) and frozen_goal is not None:
            focus = value.get("cycle_focus")
            if isinstance(focus, str) and focus.strip() == frozen_goal.strip():
                sections[name] = _denoise_presentation_value(
                    {
                        **{k: v for k, v in value.items() if k != "cycle_focus"},
                        "cycle_focus_same_as_goal": True,
                    },
                    path=(name,),
                    context_pack_ref=context_pack_ref,
                )
                continue
        if name in scientific_inputs or name in {"cycle_ref", "foreground_epoch"}:
            sections[name] = _denoise_presentation_value(
                value, path=(name,), context_pack_ref=context_pack_ref
            )
        else:
            sections[name] = preview(value, [name])
    view = {"stage": stage,
            "source_context_pack_ref": context_pack_ref,
            "reader": reader([]), "sections": sections,
            "section_delivery": {name: "preview" if name in previewed_sections else "complete"
                                 for name in sections}}
    view["research_notes_reader"] = {
        "operation_id": "research_memory.research_notes.read",
        "arguments": {
            "context_pack_ref": context_pack_ref,
            "source": "research_notes",
            "index_offset": 0,
        },
    }
    from meta_research.human_research_context import human_research_reader
    view["human_guidance_reader"] = human_research_reader()
    if stage in {"idea", "plan", "bundle", "reasoning"}:
        view["formal_human_guidance_reader"] = {"operation_id": "human_guidance.read", "arguments": {}}
    if rg_overview is not None:
        view["rg_overview"] = rg_overview
    if summaries_by_commit:
        view["target_result_summaries"] = [
            deepcopy(item) for item in summaries_by_commit.values()
        ]
    predecessors = context_pack.get("prior_accepted_bindings", [])
    if isinstance(predecessors, list):
        view["predecessor_research_notes_readers"] = [
            {
                "operation_id": "research_memory.research_notes.read",
                "arguments": {
                    "context_pack_ref": context_pack_ref,
                    "source": "research_notes",
                    "index_offset": 0,
                    "predecessor_ref": item["commit_ref"],
                },
            }
            for item in predecessors[:HISTORY_LIMIT]
            if isinstance(item, dict) and isinstance(item.get("commit_ref"), str)
        ]
    # Small scientific notes must remain visible even when the surrounding
    # completion/proof tree is too large for a preview page. These excerpts
    # retain the exact path into the frozen source and are not new authority.
    current_notes = []
    notes_meta: dict[str, dict[str, int]] = {}
    if "prior_accepted_bindings" not in scientific_inputs and isinstance(predecessors, list):
        shown_predecessors = predecessors[:3]
        if predecessors:
            notes_meta["predecessors"] = {
                "shown_count": len(shown_predecessors),
                "total_count": len(predecessors),
            }
        for index, binding in enumerate(shown_predecessors):
            if not isinstance(binding, dict) or not isinstance(binding.get("commit_ref"), str):
                continue
            closure = binding.get("closure", {})
            note = binding.get("handoff_notes")
            if note is not None:
                original = note
                note = bounded_text(note.get("text", note) if isinstance(note, dict) else note, 2048)
                if isinstance(original, dict) and type(original.get("source_utf8_bytes")) is int:
                    note["source_utf8_bytes"] = max(note["source_utf8_bytes"], original["source_utf8_bytes"])
                    note["truncated"] = note["source_utf8_bytes"] > len(note["text"].encode())
            if note is None and isinstance(closure, dict) and isinstance(closure.get("notes"), str):
                note = bounded_text(closure["notes"], 2048)
            current_notes.append({
                "stage": "reasoning", "source_commit_ref": binding["commit_ref"],
                "source_outcome_ref": binding.get("outcome_ref"),
                "notes": note,
                "scientific_summary": bounded_text(binding["scientific_summary"], 4096)
                                      if binding.get("scientific_summary") is not None else None,
                "reader": {
                    "operation_id": "research_memory.stage_context.read",
                    "arguments": {
                        "context_pack_ref": context_pack_ref,
                        "source": "predecessor_closure",
                        "source_ref": binding["commit_ref"],
                    },
                },
            })
    upstream = context_pack.get("upstream_stage_closure", [])
    if "upstream_stage_closure" not in scientific_inputs and isinstance(upstream, list):
        start_index = max(0, len(upstream) - 3)
        if upstream:
            notes_meta["upstream_stage_closure"] = {
                "shown_count": len(upstream) - start_index,
                "total_count": len(upstream),
            }
        for index in range(start_index, len(upstream)):
            binding = upstream[index]
            if not isinstance(binding, dict) or not isinstance(binding.get("closure"), dict):
                continue
            notes = binding["closure"].get("notes")
            if isinstance(notes, str) and notes.strip():
                current_notes.append({
                    "stage": binding.get("stage"),
                    "source_commit_ref": binding.get("commit_ref"),
                    "notes": bounded_text(notes, 2048),
                    "reader": reader(["upstream_stage_closure", index, "closure", "notes"]),
                })
            research_notes = binding["closure"].get("research_notes", [])
            if isinstance(research_notes, list):
                shown_notes = research_notes[:2]
                for note_index, note in enumerate(shown_notes):
                    if isinstance(note, dict):
                        current_notes.append({
                            "stage": binding.get("stage"),
                            "source_commit_ref": binding.get("commit_ref"),
                            "research_note": preview(note, ["upstream_stage_closure", index,
                                                          "closure", "research_notes", note_index]),
                            "shown_count": len(shown_notes),
                            "total_count": len(research_notes),
                            "reader": reader(["upstream_stage_closure", index, "closure",
                                              "research_notes", note_index]),
                        })
    if current_notes:
        view["current_handoff_notes"] = current_notes
        if notes_meta:
            view["current_handoff_notes_meta"] = notes_meta
    # A few large current obligations can still exceed the aggregate budget.
    # Replace the largest previews by exact read pointers, never silently trim
    # the Owner's source or pretend the preview satisfies an evidence gate.
    def folded_section(key: str) -> dict[str, object]:
        folded: dict[str, object] = {"omitted_from_preview": True, "reader": reader([key])}
        if stage == "reasoning" and key == "research_context":
            folded["graph_binding"] = {
                "omitted_from_preview": True,
                "reader": reader([key, "graph_binding"]),
            }
        return folded

    def optional_view_bytes():
        return len(_json({**view, "sections": {key: value for key, value in sections.items()
                                             if key not in scientific_inputs}}).encode())

    while optional_view_bytes() > CONTEXT_VIEW_MAX_BYTES:
        candidates = [(len(_json(v).encode()), k) for k, v in sections.items()
                      if k not in scientific_inputs
                      and not (isinstance(v, dict) and v.get("omitted_from_preview"))
                      and len(_json(v).encode()) > len(_json(folded_section(k)).encode())]
        if not candidates:
            handoff_notes = view.get("current_handoff_notes")
            if isinstance(handoff_notes, list) and handoff_notes:
                if not all(
                    isinstance(item, dict) and item.get("omitted_from_preview")
                    for item in handoff_notes
                ):
                    view["current_handoff_notes"] = [
                        {
                            **{
                                k: v
                                for k, v in item.items()
                                if k in ("stage", "source_commit_ref", "source_outcome_ref", "reader")
                                and v is not None
                            },
                            "omitted_from_preview": True,
                        }
                        for item in handoff_notes
                    ]
                    view["section_delivery"]["current_handoff_notes"] = "omitted"
                    continue
                first_reader = (
                    handoff_notes[0].get("reader")
                    if isinstance(handoff_notes[0], dict)
                    else None
                )
                fallback_reader = (
                    reader(["upstream_stage_closure"])
                    if "upstream_stage_closure" in context_pack
                    else (first_reader if isinstance(first_reader, dict) else reader([]))
                )
                view["current_handoff_notes"] = {
                    "omitted_from_preview": True,
                    "count": len(handoff_notes),
                    "reader": fallback_reader,
                }
                view["section_delivery"]["current_handoff_notes"] = "omitted"
                continue
            if "current_handoff_notes_meta" in view:
                view.pop("current_handoff_notes_meta", None)
                continue
            pred_readers = view.get("predecessor_research_notes_readers")
            if isinstance(pred_readers, list) and pred_readers:
                if len(pred_readers) > 3:
                    view["predecessor_research_notes_readers"] = pred_readers[:3]
                else:
                    view.pop("predecessor_research_notes_readers", None)
                continue
            if "target_result_summaries" in view:
                summaries_val = view["target_result_summaries"]
                if isinstance(summaries_val, list):
                    view["target_result_summaries"] = {
                        "omitted_from_preview": True,
                        "count": len(summaries_val),
                        "commit_refs": [
                            item.get("commit_ref")
                            for item in summaries_val
                            if isinstance(item, dict) and item.get("commit_ref")
                        ],
                    }
                else:
                    view.pop("target_result_summaries", None)
                continue
            if isinstance(handoff_notes, dict) and isinstance(view.get("rg_overview"), dict):
                view.pop("current_handoff_notes", None)
                continue
            overview = view.get("rg_overview")
            if isinstance(overview, dict):
                if not overview.get("omitted_from_preview"):
                    view["rg_overview"] = {
                        "schema_ref": overview.get("schema_ref"),
                        **({"status": overview["status"]} if "status" in overview else {}),
                        "omitted_from_preview": True,
                        "counts": {
                            k: overview[k].get("count")
                            for k in ("question_tree", "baselines", "datasets", "environments", "literature", "human_requests", "materials")
                            if isinstance(overview.get(k), dict)
                        },
                    }
                    continue
                view.pop("rg_overview", None)
                continue
            raise ValueError("context_presentation_identity_too_large")
        _, key = max(candidates)
        sections[key] = folded_section(key)
        view["section_delivery"][key] = "omitted"
    # The context budget covers optional reading views. Current contracts and
    # selected actual input manifests retain every byte even when individually
    # larger than that budget; their size depends on this task, not all Cycles.
    if required_material:
        view["required_material"] = required_material
    if _observe:
        _observe_context_projection(stage, context_pack, view, context_pack_ref, context_pack_hash)
    return view


def stage_context_json(stage: str, context_pack: dict, *, context_pack_ref: str,
                       context_pack_hash: str,
                       extra_required_material: dict[str, object] | None = None,
                       rg_overview: dict[str, object] | None = None,
                       target_result_summaries: dict[str, dict[str, object]] | None = None) -> str:
    """Render once and reuse its actual byte representation for diagnostics."""
    view = stage_context_view(stage, context_pack, context_pack_ref=context_pack_ref,
                              context_pack_hash=context_pack_hash, _observe=False,
                              extra_required_material=extra_required_material,
                              rg_overview=rg_overview,
                              target_result_summaries=target_result_summaries)
    rendered, section_sizes, required_size = _encode_context_view(view,
        measure=LOGGER.isEnabledFor(logging.INFO))
    _observe_context_projection(stage, context_pack, view, context_pack_ref, context_pack_hash,
        rendered=rendered, section_sizes=section_sizes, required_size=required_size)
    return rendered


def _encode_context_view(view, *, measure):
    # Sections can contain a large complete scientific handoff. Encode each
    # value once, then assemble canonical object spelling from those fragments.
    # The same fragments supply per-section sizes when diagnostics are enabled.
    sections = {name: _json(value) for name, value in view["sections"].items()}
    fields = {name: _json(value) for name, value in view.items() if name != "sections"}
    fields["sections"] = "{" + ",".join(_json(name) + ":" + sections[name]
        for name in sorted(sections)) + "}"
    rendered = "{" + ",".join(_json(name) + ":" + fields[name] for name in sorted(fields)) + "}"
    section_sizes = {name: len(value.encode("utf-8")) for name, value in sections.items()} if measure else None
    required_size = len(fields.get("required_material", "{}").encode("utf-8")) if measure else None
    return rendered, section_sizes, required_size


def _observe_context_projection(stage, source, view, source_ref, source_hash,
                                *, rendered=None, section_sizes=None, required_size=None):
    if not LOGGER.isEnabledFor(logging.INFO):
        return
    sections = view["sections"]
    if rendered is None:
        rendered, section_sizes, required_size = _encode_context_view(view, measure=True)
    encoded_view = rendered.encode("utf-8")
    LOGGER.info("context_projection %s", _json({
        "stage": stage, "source_ref": source_ref, "source_hash": source_hash,
        "projection_hash": hashlib.sha256(encoded_view).hexdigest(),
        "default_input_utf8_bytes": len(encoded_view),
        "optional_context_budget_utf8_bytes": CONTEXT_VIEW_MAX_BYTES,
        "section_utf8_bytes": section_sizes,
        "required_material_utf8_bytes": required_size,
        "omitted_sections": [name for name, value in sections.items()
                             if isinstance(value, dict) and value.get("omitted_from_preview")],
        "compression_location": "stage_context_view",
        "exact_source_reader": view["reader"],
    }))


class ExactContextPages:
    """Bounded representations of already-authorized immutable Owner sources.

    Keys are supplied only after the caller rechecks its current authority and
    exact source binding. Unrevisioned history/index values must omit identity.
    Neither source authorization nor mutable file verification is cached here.
    """

    def __init__(self, *, max_bytes=8 * 1024 * 1024, max_entries=128):
        self.max_bytes, self.max_entries = max_bytes, max_entries
        self._entries = OrderedDict()
        self._bytes = 0
        self._lock = RLock()

    def representation(self, node, identity, path):
        key = (identity, tuple((type(part).__name__, part) for part in path))
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                return self._entries[key]
            raw = _json(node).encode('utf-8')
            value = raw, hashlib.sha256(raw).hexdigest()
            if len(raw) <= self.max_bytes and self.max_entries > 0:
                while self._entries and (self._bytes + len(raw) > self.max_bytes
                                         or len(self._entries) >= self.max_entries):
                    _, removed = self._entries.popitem(last=False)
                    self._bytes -= len(removed[0])
                self._entries[key] = value
                self._bytes += len(raw)
            return value


class ContextReadError(ValueError):
    """A repairable selection error for this exact context reader."""

    def __init__(self, code, field, message, correction):
        super().__init__(code)
        self.code = code
        self.details = {"path": [field], "message": message, "correction": correction}


def context_read_page(
    value: object,
    *,
    path: list[str | int],
    offset: int,
    limit: int,
    cache: ExactContextPages | None = None,
    identity: tuple | None = None,
    source_ref: str = "context",
    entry_path: str | None = None,
    access_path: str | None = None,
) -> dict[str, object]:
    """Exact JSON text byte page, not a filesystem path or object truncation."""
    from meta_research.owners.common import OwnerConflict
    from meta_research.research_pagination import (
        MAX_BYTE_PAGE_LIMIT,
        decode_utf8_window,
        text_byte_page,
    )

    if type(offset) is not int or offset < 0:
        raise ContextReadError("stage_context_page_invalid", "offset",
            "offset must be a nonnegative integer.", "Use 0 or the returned next_offset.")
    if type(limit) is not int or not 1 <= limit <= MAX_BYTE_PAGE_LIMIT:
        raise ContextReadError("stage_context_page_invalid", "limit",
            f"limit must be between 1 and {MAX_BYTE_PAGE_LIMIT} bytes.", "Use limit=16384.")
    if not isinstance(path, list) or len(path) > 16:
        raise ContextReadError("stage_context_path_invalid", "path",
            "path must be a JSON path with at most 16 segments.", "Use path=[] to read the root.")
    node: Any = value
    for key in path:
        if isinstance(node, dict) and isinstance(key, str) and key in node:
            node = node[key]
        elif isinstance(node, list) and (type(key) is int or isinstance(key, str) and key.isdecimal()) and 0 <= int(key) < len(node):
            node = node[int(key)]
        else:
            raise ContextReadError("stage_context_path_invalid", "path",
                "path does not select an existing value.", "Read path=[] and select an existing key or index.")
    if cache is not None and identity is not None:
        raw, content_hash = cache.representation(node, identity, path)
    else:
        raw = _json(node).encode("utf-8")
        content_hash = hashlib.sha256(raw).hexdigest()
    if offset > len(raw) or (offset < len(raw) and raw[offset] & 0xC0 == 0x80):
        raise ContextReadError("stage_context_offset_invalid", "offset",
            "offset is outside the source or splits a UTF-8 character.", "Use 0 or the returned next_offset.")
    chunk = raw[offset:offset + limit]
    peek = raw[offset:offset + min(4, len(raw) - offset)]
    try:
        decoded_text, consumed, is_binary = decode_utf8_window(
            chunk,
            offset=offset,
            limit=limit,
            total_bytes=len(raw),
            peek=peek,
        )
    except OwnerConflict as error:
        if error.code == "content_page_invalid":
            raise ContextReadError(
                "stage_context_limit_too_small",
                "limit",
                "limit cannot fit the next UTF-8 character.",
                "Keep offset and increase limit.",
            ) from error
        raise ContextReadError(
            "stage_context_offset_invalid",
            "offset",
            "offset is outside the source or splits a UTF-8 character.",
            "Use 0 or the returned next_offset.",
        ) from error
    if is_binary or decoded_text is None:
        decoded_text = chunk.decode("utf-8", errors="strict")
        consumed = len(chunk)
    complete = (len(raw) == 0 and offset == 0) or (offset + consumed >= len(raw))
    next_offset = None if complete else offset + consumed
    return text_byte_page(
        source_ref=source_ref,
        entry_path=entry_path,
        text=decoded_text,
        offset=offset,
        next_offset=next_offset,
        total_bytes=len(raw),
        complete=complete,
        access_path=access_path,
        content_hash=content_hash,
        path=path,
        offset_unit="utf8_bytes",
    )


def reasoning_handoff_reference(binding: dict) -> dict[str, object]:
    closure = binding.get("closure", {})
    return {"kind": "ReasoningHandoffReference", "cycle_ref": binding["cycle_ref"],
            "commit_ref": binding["commit_ref"], "outcome_ref": binding["outcome_ref"],
            "closure_hash": hashlib.sha256(_json(closure).encode()).hexdigest(),
            "receipt": binding["receipt"], "outcome_receipt": binding["outcome_receipt"],
            "scientific_summary": closure.get("scientific_summary"),
            **({"handoff_notes": {"text": closure["notes"],
                                  "source_utf8_bytes": len(closure["notes"].encode("utf-8")),
                                  "truncated": False}}
               if isinstance(closure.get("notes"), str) and closure["notes"].strip() else {}),
            **({"research_notes": closure["research_notes"]} if closure.get("research_notes") else {}),
            "exact_reader": "research_memory.stage_context.read"}


def stage_position_prompt(request, stage: str) -> str:
    """Render only the immutable position bound to this exact request."""
    from meta_research.cycle_position import format_cycle_position_line
    position = request.context_pack.get("cycle_position")
    focus_same_as_goal = False
    if (
        getattr(request, "native_session_ref", None) is None
        and isinstance(position, dict)
        and isinstance(position.get("cycle_focus"), str)
    ):
        frozen_goal = _frozen_goal_text(request.context_pack)
        if frozen_goal is not None and position["cycle_focus"].strip() == frozen_goal.strip():
            focus_same_as_goal = True
    return format_cycle_position_line(
        position,
        stage=stage,
        cycle_ref=request.context_pack["cycle_ref"],
        focus_same_as_goal=focus_same_as_goal,
    )
