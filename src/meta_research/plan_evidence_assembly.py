"""Assemble authoritative Plan selected_evidence_bindings via resolve_quest_evidence_ref.

All cited ``obligations[].evidence_uses[].evidence_ref`` values are verified
against the Quest through the single unified resolver.  64-hex hashes are
stripped from projected bindings so no internal digest leaks to Agents.
"""
from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
import re

from meta_research.errors import ContractViolation, ValidationIssue, ValidationIssueCollector
from meta_research.evidence_resolution import ResolvedEvidenceRef, resolve_quest_evidence_ref
from meta_research.owners.common import canonical_json
from meta_research.plan_contract import PlanContractError, plan_cited_evidence_ref_paths


_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _strip_hex64_fields(mapping: object) -> dict[str, object]:
    if not isinstance(mapping, dict):
        return {}
    cleaned: dict[str, object] = {}
    for key, value in mapping.items():
        if isinstance(value, str) and _HEX64_RE.fullmatch(value):
            continue
        if isinstance(value, dict):
            cleaned[key] = _strip_hex64_fields(value)
        elif isinstance(value, (list, tuple)):
            cleaned[key] = [
                _strip_hex64_fields(item) if isinstance(item, dict) else item
                for item in value
                if not (isinstance(item, str) and _HEX64_RE.fullmatch(item))
            ]
        else:
            cleaned[key] = deepcopy(value)
    return cleaned


def sanitize_resolved_evidence_binding(resolved: ResolvedEvidenceRef) -> dict[str, object]:
    """Convert a ResolvedEvidenceRef to a JSON-safe binding with zero 64-hex hashes."""
    raw = resolved.as_dict()
    reader = raw.get("reader")
    clean_reader = {
        "operation_id": reader["operation_id"] if isinstance(reader, dict) else "",
        "arguments": _strip_hex64_fields(reader.get("arguments") if isinstance(reader, dict) else {}),
    }
    raw["reader"] = clean_reader
    raw["metadata"] = _strip_hex64_fields(raw.get("metadata"))
    return raw


def resolve_plan_selected_evidence_bindings(
    plan: dict[str, object],
    *,
    research_graph: object,
    quest_ref: str,
    research_memory: object | None = None,
    human_collaboration: object | None = None,
) -> tuple[list[dict[str, object]], tuple[ValidationIssue, ...]]:
    """Resolve all cited evidence_refs in obligations[].evidence_uses[] via the unified resolver."""
    collector = ValidationIssueCollector()
    bindings: list[dict[str, object]] = []
    seen_canonical: set[str] = set()
    remap: dict[str, str] = {}

    for ref, path in plan_cited_evidence_ref_paths(plan):
        try:
            resolved = resolve_quest_evidence_ref(
                quest_ref,
                ref,
                research_graph=research_graph,
                research_memory=research_memory,
                human_collaboration=human_collaboration,
                path=path,
            )
        except ContractViolation as error:
            if error.issues:
                collector.extend(error.issues)
            else:
                collector.add(
                    error.code,
                    path=error.path or path,
                    expected=error.expected,
                    message=error.message or "Evidence reference is not valid or not accessible in this Quest.",
                )
            continue
        if resolved.canonical_ref != ref:
            remap[ref] = resolved.canonical_ref
        if resolved.canonical_ref not in seen_canonical:
            seen_canonical.add(resolved.canonical_ref)
            bindings.append(sanitize_resolved_evidence_binding(resolved))

    if remap and isinstance(plan.get("obligations"), list):
        for obligation in plan["obligations"]:
            if not isinstance(obligation, dict) or not isinstance(obligation.get("evidence_uses"), list):
                continue
            for use in obligation["evidence_uses"]:
                if isinstance(use, dict) and use.get("evidence_ref") in remap:
                    use["evidence_ref"] = remap[use["evidence_ref"]]

    return bindings, collector.issues


def assemble_plan_selected_evidence_bindings(
    plan: dict[str, object],
    *,
    frozen_catalog: Sequence[dict[str, object]] = (),
    research_graph: object | None = None,
    quest_ref: str | None = None,
    research_memory: object | None = None,
    human_collaboration: object | None = None,
) -> dict[str, object]:
    """Return a PlanDocument copy with unified ``selected_evidence_bindings`` assembled."""
    del frozen_catalog
    if not isinstance(plan, dict):
        return plan
    result = deepcopy(plan)
    if research_graph is None or not quest_ref:
        result.setdefault("selected_evidence_bindings", [])
        return result
    bindings, issues = resolve_plan_selected_evidence_bindings(
        result,
        research_graph=research_graph,
        quest_ref=quest_ref,
        research_memory=research_memory,
        human_collaboration=human_collaboration,
    )
    if issues:
        collector = ValidationIssueCollector()
        collector.extend(issues)
        raise PlanContractError(
            "plan_selected_evidence_unknown",
            diagnostic=canonical_json(collector.as_stage_rejection(max_items=8)),
            issues=issues,
        )
    result["selected_evidence_bindings"] = bindings
    return result
