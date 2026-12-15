"""Unified Quest-scoped evidence reference resolver (`resolve_quest_evidence_ref`).

Single backend authority for verifying and resolving agent-cited `evidence_refs`
across three legal evidence categories (r9 §3.3 / §9.0 / D14):
  1. Empirical outcomes (`target_commit_*` including multi-Run whole-commit refs
     without `ambiguous`, `variant_run_*`, `evaluation_attempt_*`, `metric_result_*`,
     `reasoning_outcome_*`, `baseline_*`, `dataset_*`, `dataset_version_*`,
     `environment_*`, `asset_version_*`, `soft_constraint_*`, `literature_reference_*`).
  2. External literature (`literature_snapshot_*`, `literature_*`, and clean
     `paper_id` such as `doi:...` / `arxiv:...` / `openalex:...`).
  3. Human inputs & mounted materials (`M1`/`M2`..., `human_response_*`,
     `guidance_delivery_*`, `human_request_*`, `guidance_effect_*`, `goal_rev_*`).

Anti-Oracle guarantee: nonexistent references, out-of-Quest references, hidden
materials, withdrawn human responses, and unadopted snapshots all raise a
byte-identical `ContractViolation("reference.invalid", ...)` with zero existence
leakage. Real ledger corruption (`InvariantViolation`) and database/OS failures
propagate unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any, Mapping

from sqlalchemy import text

from meta_research.errors import ContractViolation, InvariantViolation
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.owners.quest_goals import (
    query_goal_revision_in_transaction,
    verify_goal_revision_ancestry_in_transaction,
)
from meta_research.work_materials import MATERIAL_KEY_RE, resolve_quest_material_ref

_INVALID_REFERENCE_MESSAGE = (
    "Evidence reference is not valid or not accessible in this Quest."
)

# Scope/not-found legacy OwnerConflict codes that map to anti-Oracle reference.invalid.
# Corruption/infrastructure codes are NOT listed here and will propagate honestly.
_NOT_FOUND_OR_SCOPE_CODES = frozenset({
    "asset_quest_scope_invalid",
    "asset_version_not_found",
    "dataset_not_found",
    "dataset_quest_scope_invalid",
    "environment_not_found",
    "environment_quest_scope_invalid",
    "literature_not_found",
    "literature_quest_scope_invalid",
    "material_not_visible",
    "material_reference_not_found",
    "quest_goal_revision_invalid",
    "quest_goal_revision_not_found",
    "research_guidance_not_found",
    "research_guidance_quest_scope_invalid",
    "research_help_request_not_found",
    "research_help_request_unbound",
    "research_help_response_not_found",
    "research_help_response_unbound",
    "research_help_response_withdrawn",
    "content_source_unbound",
    "content_version_unbound",
})


@dataclass(frozen=True, slots=True)
class ResolvedEvidenceRef:
    """Verified, Quest-scoped evidence resolution with canonical `ReaderRef`."""

    entity_kind: str
    category: str
    canonical_ref: str
    internal_ref: str
    quest_ref: str
    reader: dict[str, object]
    metadata: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "entity_kind": self.entity_kind,
            "category": self.category,
            "canonical_ref": self.canonical_ref,
            "quest_ref": self.quest_ref,
            "reader": self.reader,
            "metadata": dict(self.metadata),
        }


def _raise_invalid_reference(path: str | None) -> Any:
    raise ContractViolation(
        "reference.invalid",
        path=path,
        message=_INVALID_REFERENCE_MESSAGE,
    )


def _canonical_reader(operation_id: str, arguments: Mapping[str, object]) -> dict[str, object]:
    return {"operation_id": operation_id, "arguments": dict(arguments)}


def _normalize_paper_id(ref: str) -> str:
    stripped = ref.strip()
    lower = stripped.lower()
    if lower.startswith("doi:"):
        return "doi:" + stripped[4:].strip().lower()
    if lower.startswith("arxiv:"):
        return "arxiv:" + stripped[6:].strip().lower()
    if lower.startswith("openalex:"):
        return "openalex:" + stripped[9:].strip().upper()
    return stripped


def _strip_stored_paper_version_suffix(value: str) -> str:
    """Strip an internal stored `@<version>` suffix (never applied to caller input)."""
    if "@" in value and not value.lower().startswith("http"):
        head, tail = value.rsplit("@", 1)
        if head and tail:
            return head
    return value


def _paper_id_matches(stored_raw: str, target_norm: str, *, caller_has_version: bool) -> int | None:
    """Return match priority (0=exact, 1=clean caller matched stored versioned id) or None."""
    stored_norm = _normalize_paper_id(stored_raw)
    if stored_norm == target_norm:
        return 0
    if not caller_has_version:
        stored_clean = _strip_stored_paper_version_suffix(stored_norm)
        if stored_clean != stored_norm and stored_clean == target_norm:
            return 1
    return None


def _resolve_target_commit(connection, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT c.commit_ref, c.target_ref "
            "FROM rg_target_commits c "
            "JOIN rg_targets t ON t.target_ref = c.target_ref "
            "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
            "WHERE c.commit_ref = :ref AND g.quest_ref = :quest"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if row is None:
        return None
    target_ref = str(row.target_ref)
    variant_run_refs: list[str] = []
    run_rows = connection.execute(
        text(
            "SELECT DISTINCT e.variant_run_ref "
            "FROM rg_target_root_formal_entities e "
            "JOIN rg_target_root_measurements m ON m.measurement_ref = e.measurement_ref "
            "WHERE m.target_ref = :target_ref AND e.variant_run_ref IS NOT NULL "
            "ORDER BY e.ordinal ASC, e.link_ref ASC"
        ),
        {"target_ref": target_ref},
    ).all()
    for r in run_rows:
        if r.variant_run_ref and str(r.variant_run_ref) not in variant_run_refs:
            variant_run_refs.append(str(r.variant_run_ref))
    unassessed = connection.execute(
        text(
            "SELECT DISTINCT variant_run_ref FROM rg_target_root_unassessed_runs "
            "WHERE target_ref = :target_ref AND variant_run_ref IS NOT NULL "
            "ORDER BY association_ref ASC"
        ),
        {"target_ref": target_ref},
    ).all()
    for r in unassessed:
        if r.variant_run_ref and str(r.variant_run_ref) not in variant_run_refs:
            variant_run_refs.append(str(r.variant_run_ref))
    return ResolvedEvidenceRef(
        entity_kind="target_commit",
        category="empirical",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader(
            "research_graph.target_formal_results.read",
            {"target_ref": target_ref},
        ),
        metadata={
            "target_ref": target_ref,
            "variant_run_refs": tuple(variant_run_refs),
        },
    )


def _resolve_variant_run(connection, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT vr.variant_run_ref, ev.baseline_ref "
            "FROM rg_variant_runs vr "
            "JOIN rg_experiment_variants ev ON ev.variant_ref = vr.variant_ref "
            "JOIN rg_experiment_baselines bl ON bl.baseline_ref = ev.baseline_ref "
            "WHERE vr.variant_run_ref = :ref AND bl.quest_ref = :quest"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if row is None:
        return None
    target_ref: str | None = None
    in_formal_entities = False
    fe = connection.execute(
        text(
            "SELECT m.target_ref "
            "FROM rg_target_root_formal_entities e "
            "JOIN rg_target_root_measurements m ON m.measurement_ref = e.measurement_ref "
            "JOIN rg_targets t ON t.target_ref = m.target_ref "
            "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
            "WHERE e.variant_run_ref = :ref AND g.quest_ref = :quest LIMIT 1"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if fe is not None:
        in_formal_entities = True
        target_ref = str(fe.target_ref)
    if not in_formal_entities:
        ur = connection.execute(
            text(
                "SELECT u.target_ref "
                "FROM rg_target_root_unassessed_runs u "
                "JOIN rg_targets t ON t.target_ref = u.target_ref "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "WHERE u.variant_run_ref = :ref AND g.quest_ref = :quest LIMIT 1"
            ),
            {"ref": ref, "quest": quest_ref},
        ).first()
        if ur is not None:
            target_ref = str(ur.target_ref)
    reader = (
        _canonical_reader("research_graph.formal_results.read", {"ref": ref})
        if in_formal_entities or target_ref is None
        else _canonical_reader("research_graph.target_formal_results.read", {"target_ref": target_ref})
    )
    return ResolvedEvidenceRef(
        entity_kind="variant_run",
        category="empirical",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=reader,
        metadata={
            "baseline_ref": str(row.baseline_ref),
            **({"target_ref": target_ref} if target_ref is not None else {}),
        },
    )


def _resolve_evaluation_attempt(connection, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT ea.evaluation_attempt_ref, ea.variant_run_ref, v.baseline_ref "
            "FROM rg_evaluation_attempts ea "
            "JOIN rg_variant_runs vr ON vr.variant_run_ref = ea.variant_run_ref "
            "JOIN rg_experiment_variants v ON v.variant_ref = vr.variant_ref "
            "JOIN rg_experiment_baselines bl ON bl.baseline_ref = v.baseline_ref "
            "WHERE ea.evaluation_attempt_ref = :ref AND bl.quest_ref = :quest"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if row is None:
        return None
    return ResolvedEvidenceRef(
        entity_kind="evaluation_attempt",
        category="empirical",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader("research_graph.formal_results.read", {"ref": ref}),
        metadata={
            "variant_run_ref": str(row.variant_run_ref),
            "baseline_ref": str(row.baseline_ref),
        },
    )


def _resolve_metric_result(connection, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    root_row = connection.execute(
        text(
            "SELECT e.metric_result_ref, e.evaluation_attempt_ref, m.target_ref "
            "FROM rg_target_root_formal_entities e "
            "JOIN rg_target_root_measurements m ON m.measurement_ref = e.measurement_ref "
            "JOIN rg_targets t ON t.target_ref = m.target_ref "
            "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
            "WHERE e.metric_result_ref = :ref AND g.quest_ref = :quest LIMIT 1"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if root_row is not None:
        return ResolvedEvidenceRef(
            entity_kind="metric_result",
            category="empirical",
            canonical_ref=ref,
            internal_ref=ref,
            quest_ref=quest_ref,
            reader=_canonical_reader("research_graph.formal_results.read", {"ref": ref}),
            metadata={
                "target_ref": str(root_row.target_ref),
                "evaluation_attempt_ref": str(root_row.evaluation_attempt_ref)
                if root_row.evaluation_attempt_ref
                else None,
            },
        )
    native_row = connection.execute(
        text(
            "SELECT mr.metric_result_ref, mr.evaluation_attempt_ref, bl.baseline_ref "
            "FROM rg_metric_results mr "
            "JOIN rg_evaluation_attempts ea ON ea.evaluation_attempt_ref = mr.evaluation_attempt_ref "
            "JOIN rg_variant_runs vr ON vr.variant_run_ref = ea.variant_run_ref "
            "JOIN rg_experiment_variants v ON v.variant_ref = vr.variant_ref "
            "JOIN rg_experiment_baselines bl ON bl.baseline_ref = v.baseline_ref "
            "WHERE mr.metric_result_ref = :ref AND bl.quest_ref = :quest LIMIT 1"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if native_row is None:
        return None
    attempt_ref = str(native_row.evaluation_attempt_ref)
    return ResolvedEvidenceRef(
        entity_kind="metric_result",
        category="empirical",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader("research_graph.formal_results.read", {"ref": attempt_ref}),
        metadata={
            "evaluation_attempt_ref": attempt_ref,
            "baseline_ref": str(native_row.baseline_ref),
        },
    )


def _resolve_baseline(connection, research_graph, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT baseline_ref FROM rg_experiment_baselines "
            "WHERE baseline_ref = :ref AND quest_ref = :quest"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if row is None:
        return None
    query_baseline = getattr(research_graph, "query_baseline", None)
    if callable(query_baseline):
        if query_baseline(ref, quest_ref=quest_ref) is None:
            return None
    return ResolvedEvidenceRef(
        entity_kind="baseline",
        category="empirical",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader("research_graph.baselines.read", {"baseline_ref": ref}),
    )


def _resolve_reasoning_outcome(connection, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT outcome_ref, scientific_outcome_ref, transition_json "
            "FROM rg_reasoning_outcome_decisions "
            "WHERE (outcome_ref = :ref OR scientific_outcome_ref = :ref) "
            "AND decision = 'accepted' LIMIT 1"
        ),
        {"ref": ref},
    ).first()
    if row is None:
        return None
    transition = json.loads(row.transition_json)
    if not isinstance(transition, dict) or transition.get("source_quest_ref") != quest_ref:
        return None
    canonical = str(row.outcome_ref or row.scientific_outcome_ref)
    return ResolvedEvidenceRef(
        entity_kind="reasoning_outcome",
        category="empirical",
        canonical_ref=canonical,
        internal_ref=canonical,
        quest_ref=quest_ref,
        reader=_canonical_reader(
            "research_memory.content.read",
            {"source_ref": canonical, "version_ref": canonical},
        ),
        metadata={"question_ref": transition.get("source_question_ref")},
    )


def _resolve_soft_constraint(
    connection, human_collaboration, *, quest_ref: str, ref: str
) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT constraint_ref, guidance_hash, scope_ref "
            "FROM hc_soft_constraints "
            "WHERE constraint_ref = :ref AND scope_ref = :scope"
        ),
        {"ref": ref, "scope": f"quest:{quest_ref}"},
    ).first()
    if row is None:
        return None
    guidance_hash = str(row.guidance_hash)
    if human_collaboration is not None:
        reader_fn = getattr(human_collaboration, "read_research_guidance", None)
        if callable(reader_fn):
            reader_fn(ref, quest_ref=quest_ref, version_ref=guidance_hash)
    return ResolvedEvidenceRef(
        entity_kind="soft_constraint",
        category="empirical",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader(
            "human_interaction.read",
            {
                "entry_kind": "guidance",
                "constraint_ref": ref,
                "version_ref": guidance_hash,
            },
        ),
        metadata={"version_ref": guidance_hash},
    )


def _resolve_literature_snapshot(
    connection, research_memory, *, quest_ref: str, ref: str
) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT snapshot_ref, quest_ref FROM rm_literature_snapshots "
            "WHERE snapshot_ref = :ref"
        ),
        {"ref": ref},
    ).first()
    if row is None:
        return None
    if row.quest_ref is not None:
        if str(row.quest_ref) != quest_ref:
            return None
    else:
        adopted = connection.execute(
            text(
                "SELECT 1 FROM rm_question_literature_revisions "
                "WHERE quest_ref = :quest AND source_snapshot_ref = :ref LIMIT 1"
            ),
            {"quest": quest_ref, "ref": ref},
        ).first()
        if adopted is None:
            return None
    if research_memory is not None:
        query_snap = getattr(research_memory, "query_literature_snapshot", None)
        if callable(query_snap) and query_snap(ref) is None:
            return None
    return ResolvedEvidenceRef(
        entity_kind="literature_snapshot",
        category="literature",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader(
            "research_memory.content.read",
            {"source_ref": ref, "version_ref": ref},
        ),
    )


def _resolve_rg_literature(research_graph, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    query_lit = getattr(research_graph, "query_literature", None)
    if not callable(query_lit):
        return None
    record = query_lit(ref, quest_ref=quest_ref)
    if record is None:
        return None
    entity_kind = (
        "literature_reference"
        if ref.startswith("literature_reference_") or record.get("literature_reference_ref") == ref
        else "literature"
    )
    return ResolvedEvidenceRef(
        entity_kind=entity_kind,
        category="literature",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader("research_graph.literature.read", {"literature_ref": ref}),
        metadata={
            **({"record_ref": record["record_ref"]} if isinstance(record.get("record_ref"), str) else {}),
        },
    )


def _resolve_clean_paper_id(
    connection, research_graph, research_memory, *, quest_ref: str, ref: str
) -> ResolvedEvidenceRef | None:
    target_norm = _normalize_paper_id(ref)
    caller_has_version = "@" in target_norm and not target_norm.lower().startswith("http")

    # 1. Question literature revisions (Quest-scoped, Owner-verified when RM is provided)
    rev_rows = connection.execute(
        text(
            "SELECT revision_ref, question_ref, source_snapshot_ref, records_json "
            "FROM rm_question_literature_revisions "
            "WHERE quest_ref = :quest ORDER BY accepted_at DESC, revision_ref DESC"
        ),
        {"quest": quest_ref},
    ).all()
    query_rev = (
        getattr(research_memory, "query_question_literature_revision_ref", None)
        if research_memory is not None
        else None
    )
    best_rev_match: tuple[int, str, str, str] | None = None
    for rev in rev_rows:
        if callable(query_rev):
            binding = query_rev(
                question_ref=str(rev.question_ref),
                revision_ref=str(rev.revision_ref),
            )
            if binding is None:
                continue
            records = binding.get("records")
        else:
            records = json.loads(rev.records_json)
        if not isinstance(records, list):
            raise InvariantViolation("invariant.violated", message="Persisted question literature revision records are corrupt.")
        rev_matches: list[tuple[int, str]] = []
        for item in records:
            if not isinstance(item, dict):
                raise InvariantViolation("invariant.violated", message="Persisted question literature revision item is corrupt.")
            stored_ref = item.get("ref")
            if not isinstance(stored_ref, str) or not stored_ref:
                continue
            prio = _paper_id_matches(stored_ref, target_norm, caller_has_version=caller_has_version)
            if prio is not None:
                rev_matches.append((prio, stored_ref))
        if rev_matches:
            exact = [s for p, s in rev_matches if p == 0]
            if len(exact) > 1:
                return None
            if len(exact) == 1:
                candidate = (0, exact[0], str(rev.revision_ref), str(rev.source_snapshot_ref))
                if best_rev_match is None or candidate[0] < best_rev_match[0]:
                    best_rev_match = candidate
                    break
            else:
                distinct_clean = {s for _, s in rev_matches}
                if len(distinct_clean) > 1:
                    return None
                candidate = (1, rev_matches[0][1], str(rev.revision_ref), str(rev.source_snapshot_ref))
                if best_rev_match is None or candidate[0] < best_rev_match[0]:
                    best_rev_match = candidate
    if best_rev_match is not None:
        _, stored_ref, revision_ref, snapshot_ref = best_rev_match
        canonical = _strip_stored_paper_version_suffix(stored_ref) if not caller_has_version else stored_ref
        return ResolvedEvidenceRef(
            entity_kind="paper",
            category="literature",
            canonical_ref=canonical,
            internal_ref=stored_ref,
            quest_ref=quest_ref,
            reader=_canonical_reader(
                "research_memory.content.read",
                {
                    "source_ref": stored_ref,
                    "version_ref": revision_ref,
                },
            ),
            metadata={
                "revision_ref": revision_ref,
                "snapshot_ref": snapshot_ref,
            },
        )

    # 2. RG registered literature facts (Quest-scoped, prefer exact match & fulltext_status == "obtained")
    lit_rows = connection.execute(
        text(
            "SELECT ref, payload_json FROM rg_literature_facts "
            "WHERE quest_ref = :quest AND kind = 'register' "
            "ORDER BY accepted_at DESC, ref ASC"
        ),
        {"quest": quest_ref},
    ).all()
    best_lit_match: tuple[int, int, str, str] | None = None
    for lrow in lit_rows:
        payload = json.loads(lrow.payload_json)
        if not isinstance(payload, dict):
            raise InvariantViolation("invariant.violated", message="Persisted literature fact payload is corrupt.")
        rec_ref = payload.get("record_ref")
        if not isinstance(rec_ref, str) or not rec_ref:
            continue
        prio = _paper_id_matches(rec_ref, target_norm, caller_has_version=caller_has_version)
        if prio is not None:
            ft_prio = 0 if payload.get("fulltext_status") == "obtained" else 1
            candidate = (prio, ft_prio, str(lrow.ref), rec_ref)
            if best_lit_match is None or candidate[:2] < best_lit_match[:2]:
                best_lit_match = candidate
    if best_lit_match is not None:
        _, _, lit_ref, exact_rec_ref = best_lit_match
        query_lit = getattr(research_graph, "query_literature", None)
        if not callable(query_lit) or query_lit(lit_ref, quest_ref=quest_ref) is not None:
            canonical = _strip_stored_paper_version_suffix(exact_rec_ref) if not caller_has_version else exact_rec_ref
            return ResolvedEvidenceRef(
                entity_kind="paper",
                category="literature",
                canonical_ref=canonical,
                internal_ref=lit_ref,
                quest_ref=quest_ref,
                reader=_canonical_reader(
                    "research_graph.literature.read",
                    {"literature_ref": lit_ref},
                ),
                metadata={"literature_ref": lit_ref},
            )

    # 3. Quest-scoped literature snapshots metadata/ledger (supports DeepFetch v4.1 dict & list shapes)
    if research_memory is not None:
        snap_rows = connection.execute(
            text(
                "SELECT s.snapshot_ref FROM rm_literature_snapshots s "
                "WHERE s.quest_ref = :quest "
                "OR (s.quest_ref IS NULL AND EXISTS ("
                "  SELECT 1 FROM rm_question_literature_revisions r "
                "  WHERE r.quest_ref = :quest AND r.source_snapshot_ref = s.snapshot_ref"
                ")) ORDER BY s.accepted_at DESC, s.snapshot_ref ASC"
            ),
            {"quest": quest_ref},
        ).all()
        read_meta = getattr(research_memory, "read_literature_snapshot_metadata", None)
        if callable(read_meta):
            for srow in snap_rows:
                snap_ref = str(srow.snapshot_ref)
                meta = read_meta(snap_ref)
                if not isinstance(meta, dict):
                    continue
                fulltext_entry_by_ref: dict[str, str] = {}
                raw_fulltexts = meta.get("fulltexts")
                if isinstance(raw_fulltexts, list):
                    for ft in raw_fulltexts:
                        if not isinstance(ft, dict):
                            continue
                        ft_ref = ft.get("record_ref") or ft.get("paper_id")
                        ft_path = ft.get("entry_path") or ft.get("relative_path") or ft.get("local_fulltext_path")
                        if isinstance(ft_ref, str) and ft_ref and isinstance(ft_path, str) and ft_path:
                            fulltext_entry_by_ref[_normalize_paper_id(ft_ref)] = ft_path
                papers = meta.get("papers") if isinstance(meta.get("papers"), list) else []
                ledger = meta.get("papers_ledger") if isinstance(meta.get("papers_ledger"), dict) else {}
                raw_ledger_papers = ledger.get("papers")
                if isinstance(raw_ledger_papers, dict):
                    ledger_papers = [v for v in raw_ledger_papers.values() if isinstance(v, dict)]
                elif isinstance(raw_ledger_papers, list):
                    ledger_papers = [v for v in raw_ledger_papers if isinstance(v, dict)]
                else:
                    ledger_papers = []
                best_snap: tuple[int, str, str | None] | None = None
                for p in (*papers, *ledger_papers):
                    if not isinstance(p, dict):
                        continue
                    candidates = [
                        p.get("record_ref"),
                        p.get("paper_id"),
                        f"doi:{p['doi']}" if isinstance(p.get("doi"), str) and p.get("doi") else None,
                        f"arxiv:{p['arxiv_id']}" if isinstance(p.get("arxiv_id"), str) and p.get("arxiv_id") else None,
                        f"openalex:{p['openalex_id']}" if isinstance(p.get("openalex_id"), str) and p.get("openalex_id") else None,
                    ]
                    identity = p.get("identity")
                    if isinstance(identity, dict):
                        candidates.extend([
                            identity.get("paper_id"),
                            f"doi:{identity['doi']}" if isinstance(identity.get("doi"), str) and identity.get("doi") else None,
                            f"arxiv:{identity['arxiv_id']}" if isinstance(identity.get("arxiv_id"), str) and identity.get("arxiv_id") else None,
                            f"openalex:{identity['openalex_id']}" if isinstance(identity.get("openalex_id"), str) and identity.get("openalex_id") else None,
                        ])
                    entry_path: str | None = None
                    for path_key in ("entry_path", "fulltext_entry_path", "local_fulltext_path"):
                        val = p.get(path_key)
                        if isinstance(val, str) and val.strip():
                            entry_path = val.strip()
                            break
                    if entry_path is None:
                        for c_ref in candidates:
                            if isinstance(c_ref, str) and _normalize_paper_id(c_ref) in fulltext_entry_by_ref:
                                entry_path = fulltext_entry_by_ref[_normalize_paper_id(c_ref)]
                                break
                    for cand in candidates:
                        if not isinstance(cand, str) or not cand.strip():
                            continue
                        prio = _paper_id_matches(cand, target_norm, caller_has_version=caller_has_version)
                        if prio is not None:
                            if best_snap is None or prio < best_snap[0]:
                                best_snap = (prio, cand, entry_path)
                if best_snap is not None:
                    _, matched_cand, matched_entry_path = best_snap
                    canonical = (
                        _strip_stored_paper_version_suffix(matched_cand)
                        if not caller_has_version
                        else matched_cand
                    )
                    args: dict[str, object] = {
                        "source_ref": snap_ref,
                        "version_ref": snap_ref,
                    }
                    if matched_entry_path is not None:
                        args["entry_path"] = matched_entry_path
                    return ResolvedEvidenceRef(
                        entity_kind="paper",
                        category="literature",
                        canonical_ref=canonical,
                        internal_ref=matched_cand,
                        quest_ref=quest_ref,
                        reader=_canonical_reader("research_memory.content.read", args),
                        metadata={"snapshot_ref": snap_ref},
                    )
    return None


def _resolve_human_response(
    connection, human_collaboration, *, quest_ref: str, ref: str
) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT r.response_ref, r.request_ref, q.status "
            "FROM hc_human_request_responses r "
            "JOIN owner_human_requests q ON q.request_ref = r.request_ref "
            "WHERE r.response_ref = :ref AND q.quest_ref = :quest"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if row is None or str(row.status) == "withdrawn":
        return None
    withdrawn = connection.execute(
        text(
            "SELECT 1 FROM owner_human_request_dispositions "
            "WHERE request_ref = :req AND decision = 'withdrawn' LIMIT 1"
        ),
        {"req": row.request_ref},
    ).first()
    if withdrawn is not None:
        return None
    request_ref = str(row.request_ref)
    version_ref: str | None = None
    if human_collaboration is not None:
        query_resp = getattr(human_collaboration, "query_research_help_response", None)
        if callable(query_resp):
            selected = query_resp(request_ref, ref, quest_ref=quest_ref)
            version_ref = canonical_hash(selected["response"])
    reader_args: dict[str, object] = {
        "entry_kind": "responses",
        "request_ref": request_ref,
        "response_ref": ref,
    }
    if version_ref is not None:
        reader_args["version_ref"] = version_ref
    return ResolvedEvidenceRef(
        entity_kind="human_response",
        category="human_and_material",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader("human_interaction.read", reader_args),
        metadata={
            "request_ref": request_ref,
            **({"version_ref": version_ref} if version_ref is not None else {}),
        },
    )


def _resolve_guidance_delivery(connection, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT d.delivery_ref, d.constraint_ref, d.guidance_hash, s.quest_ref "
            "FROM hc_guidance_deliveries d "
            "JOIN hc_guidance_snapshots s ON s.snapshot_ref = d.snapshot_ref "
            "WHERE d.delivery_ref = :ref AND s.quest_ref = :quest"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if row is None:
        return None
    constraint_ref = str(row.constraint_ref)
    guidance_hash = str(row.guidance_hash)
    return ResolvedEvidenceRef(
        entity_kind="guidance_delivery",
        category="human_and_material",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader(
            "human_interaction.read",
            {
                "entry_kind": "guidance",
                "constraint_ref": constraint_ref,
                "version_ref": guidance_hash,
            },
        ),
        metadata={"constraint_ref": constraint_ref, "version_ref": guidance_hash},
    )


def _resolve_human_request(
    connection, human_collaboration, *, quest_ref: str, ref: str
) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT request_ref FROM owner_human_requests "
            "WHERE request_ref = :ref AND quest_ref = :quest"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if row is None:
        return None
    args: dict[str, object] = {"entry_kind": "requests", "request_ref": ref}
    if human_collaboration is not None:
        query_req = getattr(human_collaboration, "query_research_help_request", None)
        if callable(query_req):
            req_doc = query_req(ref, quest_ref=quest_ref)
            if req_doc is None:
                return None
            from meta_research.human_research_context import _request_content_hash
            args["version_ref"] = _request_content_hash(req_doc)
    return ResolvedEvidenceRef(
        entity_kind="human_request",
        category="human_and_material",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader("human_interaction.read", args),
    )


def _resolve_guidance_effect(connection, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    row = connection.execute(
        text(
            "SELECT e.effect_key, d.constraint_ref, e.receipt_hash "
            "FROM hc_guidance_effects e "
            "JOIN hc_guidance_deliveries d ON d.delivery_ref = e.delivery_ref "
            "JOIN hc_guidance_snapshots s ON s.snapshot_ref = d.snapshot_ref "
            "WHERE e.effect_key = :ref AND e.kind = 'feedback' AND s.quest_ref = :quest"
        ),
        {"ref": ref, "quest": quest_ref},
    ).first()
    if row is None:
        return None
    return ResolvedEvidenceRef(
        entity_kind="guidance_effect",
        category="human_and_material",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader(
            "human_interaction.read",
            {
                "entry_kind": "treatments",
                "constraint_ref": str(row.constraint_ref),
                "treatment_ref": ref,
                "version_ref": str(row.receipt_hash),
            },
        ),
        metadata={"constraint_ref": str(row.constraint_ref), "version_ref": str(row.receipt_hash)},
    )


def _resolve_goal_revision(connection, *, quest_ref: str, ref: str) -> ResolvedEvidenceRef | None:
    binding = query_goal_revision_in_transaction(connection, quest_ref=quest_ref, revision_ref=ref)
    if binding is None:
        return None
    verify_goal_revision_ancestry_in_transaction(connection, binding)
    return ResolvedEvidenceRef(
        entity_kind="goal_revision",
        category="human_and_material",
        canonical_ref=ref,
        internal_ref=ref,
        quest_ref=quest_ref,
        reader=_canonical_reader("research_graph.quest_goal.read", {}),
        metadata={"sequence": binding.get("sequence", 0), "goal_revision_ref": ref},
    )


def resolve_quest_evidence_ref(
    quest_ref: str,
    ref: str,
    *,
    research_graph: Any,
    research_memory: Any | None = None,
    human_collaboration: Any | None = None,
    path: str | None = None,
) -> ResolvedEvidenceRef:
    """Verify Quest ownership/visibility and resolve any legal evidence ref to a canonical `ReaderRef`.

    Nonexistent refs, cross-Quest refs, hidden materials, withdrawn responses, and
    unadopted snapshots ALL raise a byte-identical `ContractViolation("reference.invalid")`.
    """
    if (
        not isinstance(quest_ref, str)
        or not quest_ref.strip()
        or not isinstance(ref, str)
        or not ref.strip()
        or len(ref) > 512
    ):
        _raise_invalid_reference(path)
    candidate = ref.strip()
    if candidate != ref:
        _raise_invalid_reference(path)

    resolved: ResolvedEvidenceRef | None = None
    try:
        with research_graph._database.read_snapshot() as connection:
            if MATERIAL_KEY_RE.fullmatch(candidate):
                entry = resolve_quest_material_ref(
                    connection,
                    quest_ref,
                    candidate,
                    require_visible=True,
                    allow_internal=False,
                )
                if entry is not None:
                    resolved = ResolvedEvidenceRef(
                        entity_kind="material",
                        category="human_and_material",
                        canonical_ref=entry.material_key,
                        internal_ref=entry.reference_ref,
                        quest_ref=quest_ref,
                        reader=_canonical_reader(
                            "human_interaction.read",
                            {
                                "entry_kind": "materials",
                                "reference_ref": entry.material_key,
                            },
                        ),
                        metadata={"kind": entry.selection.get("kind")},
                    )
            elif candidate.startswith("target_commit_"):
                resolved = _resolve_target_commit(connection, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith(("variant_run_", "target_root_variant_run_")):
                resolved = _resolve_variant_run(connection, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith(("evaluation_attempt_", "target_root_evaluation_attempt_")):
                resolved = _resolve_evaluation_attempt(connection, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith(("metric_result_", "target_root_metric_result_")):
                resolved = _resolve_metric_result(connection, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith("baseline_"):
                resolved = _resolve_baseline(connection, research_graph, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith("dataset_version_"):
                dv = research_graph.query_dataset_version(candidate, quest_ref=quest_ref)
                if dv is not None:
                    resolved = ResolvedEvidenceRef(
                        entity_kind="dataset_version",
                        category="empirical",
                        canonical_ref=candidate,
                        internal_ref=candidate,
                        quest_ref=quest_ref,
                        reader=_canonical_reader(
                            "research_graph.datasets.read",
                            {"dataset_version_ref": candidate},
                        ),
                    )
            elif candidate.startswith("dataset_"):
                ds = research_graph.query_dataset(candidate, quest_ref=quest_ref)
                if ds is not None:
                    resolved = ResolvedEvidenceRef(
                        entity_kind="dataset",
                        category="empirical",
                        canonical_ref=candidate,
                        internal_ref=candidate,
                        quest_ref=quest_ref,
                        reader=_canonical_reader(
                            "research_graph.datasets.read",
                            {"dataset_ref": candidate},
                        ),
                    )
            elif candidate.startswith("environment_"):
                env = research_graph.query_environment(candidate, quest_ref=quest_ref)
                if env is not None:
                    resolved = ResolvedEvidenceRef(
                        entity_kind="environment",
                        category="empirical",
                        canonical_ref=candidate,
                        internal_ref=candidate,
                        quest_ref=quest_ref,
                        reader=_canonical_reader(
                            "research_graph.environments.read",
                            {"environment_ref": candidate},
                        ),
                    )
            elif candidate.startswith("asset_version_"):
                research_graph.verify_asset_quest_scope(candidate, quest_ref=quest_ref)
                if research_memory is not None:
                    if research_memory.query_asset_version(candidate) is None:
                        resolved = None
                    else:
                        resolved = ResolvedEvidenceRef(
                            entity_kind="asset_version",
                            category="empirical",
                            canonical_ref=candidate,
                            internal_ref=candidate,
                            quest_ref=quest_ref,
                            reader=_canonical_reader(
                                "research_memory.content.read",
                                {"source_ref": candidate, "version_ref": candidate},
                            ),
                        )
                else:
                    exists = connection.execute(
                        text("SELECT 1 FROM rm_asset_versions WHERE version_ref = :ref"),
                        {"ref": candidate},
                    ).first()
                    if exists is not None:
                        resolved = ResolvedEvidenceRef(
                            entity_kind="asset_version",
                            category="empirical",
                            canonical_ref=candidate,
                            internal_ref=candidate,
                            quest_ref=quest_ref,
                            reader=_canonical_reader(
                                "research_memory.content.read",
                                {"source_ref": candidate, "version_ref": candidate},
                            ),
                        )
            elif candidate.startswith("soft_constraint_"):
                resolved = _resolve_soft_constraint(
                    connection, human_collaboration, quest_ref=quest_ref, ref=candidate
                )
            elif candidate.startswith("literature_snapshot_"):
                resolved = _resolve_literature_snapshot(
                    connection, research_memory, quest_ref=quest_ref, ref=candidate
                )
            elif candidate.startswith(("literature_reference_", "literature_")):
                resolved = _resolve_rg_literature(research_graph, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith("human_response_"):
                resolved = _resolve_human_response(
                    connection, human_collaboration, quest_ref=quest_ref, ref=candidate
                )
            elif candidate.startswith("guidance_delivery_"):
                resolved = _resolve_guidance_delivery(connection, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith("human_request_"):
                resolved = _resolve_human_request(
                    connection, human_collaboration, quest_ref=quest_ref, ref=candidate
                )
            elif candidate.startswith("guidance_effect_"):
                resolved = _resolve_guidance_effect(connection, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith(("goal_rev_", "quest_goal_revision_")):
                resolved = _resolve_goal_revision(connection, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith("reasoning_outcome_"):
                resolved = _resolve_reasoning_outcome(connection, quest_ref=quest_ref, ref=candidate)
            elif candidate.startswith("material:"):
                # Internal 64-hex material PK stays behind the system gate; agents cite M1/M2/...
                resolved = None
            else:
                # Fallback: accepted Reasoning outcomes with custom outcome_ref, clean paper_id,
                # or guidance treatment effect_key.
                resolved = _resolve_reasoning_outcome(connection, quest_ref=quest_ref, ref=candidate)
                if resolved is None:
                    resolved = _resolve_clean_paper_id(
                        connection,
                        research_graph,
                        research_memory,
                        quest_ref=quest_ref,
                        ref=candidate,
                    )
                if resolved is None:
                    resolved = _resolve_guidance_effect(connection, quest_ref=quest_ref, ref=candidate)
    except OwnerConflict as error:
        if error.code in _NOT_FOUND_OR_SCOPE_CODES:
            _raise_invalid_reference(path)
        raise

    if resolved is None:
        _raise_invalid_reference(path)
    return resolved
