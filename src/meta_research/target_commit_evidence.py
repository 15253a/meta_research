from __future__ import annotations

from meta_research.context_presentation import CATALOG_LIMIT, CATALOG_MAX_BYTES, evidence_discovery_summary

import json

from typing import cast

from meta_research.target_execution_contract import valid_target_metric_value
from meta_research.experiment_contract import AcceptedExperimentAssetRole
from meta_research.owners.common import (
    AcceptanceReceipt,
    OwnerConflict,
    canonical_hash,
    canonical_json,
    deterministic_short_ref,
)
from meta_research.owners.research_graph import (
    EvidenceReuseLeaf,
    TARGET_COMMIT_RECEIPT_KIND,
    ResearchGraphInterface,
    TargetCommit,
    TargetCommitEvidenceAuthority,
)
from meta_research.owners.research_memory import ResearchMemoryInterface
from meta_research.plan_contract import (
    EVIDENCE_REF_SCHEMA_REF,
    GENERIC_EVIDENCE_KINDS,
    adoption_binding_with_reader_quest,
)


TARGET_COMMIT_EVIDENCE_SCHEMA_REF = "meta-research/target-commit-evidence/v1"
TARGET_COMMIT_EVIDENCE_MEDIA_TYPE = (
    "application/vnd.meta-research.target-commit-evidence+json"
)
TARGET_COMMIT_EVIDENCE_CAPABILITIES = (
    "experiment_result",
    "metric_result",
    "query_support",
)


def target_adoption_binding(binding):
    from meta_research.research_pagination import canonical_reader
    return {"evidence_ref": binding.get("evidence_ref"), "source_kind": "TargetCommit",
            "source_ref": binding.get("target_commit_root_ref"), "source_binding": binding,
            "reader": canonical_reader("research_memory.content.read", {
                "source_ref": binding.get("target_commit_root_ref"),
                "version_ref": binding.get("asset_version_ref")})}


def _matches_adoption_binding(item, expected, quest_ref):
    return item == expected or item == adoption_binding_with_reader_quest(expected, quest_ref)


def target_commit_evidence_closure_refs(
    commit: TargetCommit,
) -> tuple[str, ...]:
    return tuple(ref for ref in (
        commit.target_ref,
        commit.target_run_ref,
        commit.evaluation_attempt_ref,
    ) if ref is not None)


def _has_measurement(commit: TargetCommit) -> bool:
    terminal = commit.closure.get("accepted_measurement")
    return not (isinstance(terminal, dict)
                and terminal.get("formal_measurement_accepted") is False)


def _evidence_capabilities(commit: TargetCommit) -> tuple[str, ...]:
    return (TARGET_COMMIT_EVIDENCE_CAPABILITIES if _has_measurement(commit)
            else ("experiment_result", "query_support"))


def target_commit_evidence_provenance(
    commit: TargetCommit,
) -> dict[str, object]:
    return {
        "target_commit_root_ref": commit.commit_ref,
        "provenance_closure_refs": list(target_commit_evidence_closure_refs(commit)),
        "capabilities": list(_evidence_capabilities(commit)),
        "target_commit_closure_hash": commit.closure_hash,
        **({"result_disposition": commit.result_disposition}
           if commit.result_disposition is not None else {}),
    }


def target_commit_metric_result(commit: TargetCommit) -> dict[str, object] | None:
    """Project the metric leaf from either accepted TargetCommit closure."""

    if not _has_measurement(commit):
        return None
    legacy = commit.closure.get("metric_result")
    if type(legacy) is dict:
        return cast(dict[str, object], legacy)
    root = commit.closure.get("root_measurement")
    if type(root) is not dict:
        raise OwnerConflict("target_commit_metric_result_invalid")
    root_value = cast(dict[str, object], root)
    metric_result_ref = root_value.get("metric_result_ref")
    metrics = root_value.get("metrics")
    receipt = root_value.get("receipt")
    if (
        type(metric_result_ref) is not str
        or not metric_result_ref
        or type(metrics) is not dict
        or any(
            type(key) is not str
            or not key
            or not valid_target_metric_value(value)
            for key, value in cast(dict[object, object], metrics).items()
        )
        or type(receipt) is not dict
    ):
        raise OwnerConflict("target_commit_metric_result_invalid")
    return {
        "metric_result_ref": metric_result_ref,
        "metrics": metrics,
        "receipt": receipt,
    }


def target_commit_evidence_document(
    commit: TargetCommit,
) -> dict[str, object]:
    return {
        "schema_ref": TARGET_COMMIT_EVIDENCE_SCHEMA_REF,
        "target_commit_ref": commit.commit_ref,
        "target_ref": commit.target_ref,
        "target_run_ref": commit.target_run_ref,
        "evaluation_attempt_ref": commit.evaluation_attempt_ref,
        "target_spec_hash": commit.target_spec_hash,
        "target_commit_closure_hash": commit.closure_hash,
        **({"result_disposition": commit.result_disposition}
           if commit.result_disposition is not None else {}),
        "metric_result": _target_commit_metric_document(commit),
        "result_content": commit.closure["result_content"],
        "target_commit_receipt": commit.receipt.as_public_dict(),
    }


def _target_commit_metric_document(commit: TargetCommit) -> dict[str, object] | None:
    """Read the exact metric projection frozen by this TargetCommit version."""

    if not _has_measurement(commit):
        return None
    closure = commit.closure
    value = closure.get("metric_result")
    if isinstance(value, dict):
        return value
    value = closure.get("formal_metric")
    if isinstance(value, dict):
        return value
    value = closure.get("root_measurement")
    if isinstance(value, dict):
        metric_ref = value.get("metric_result_ref")
        attempt_ref = value.get("evaluation_attempt_ref")
        metrics = value.get("metrics")
        receipt = value.get("receipt")
        if (
            isinstance(metric_ref, str)
            and metric_ref
            and attempt_ref == commit.evaluation_attempt_ref
            and isinstance(metrics, dict)
            and isinstance(receipt, dict)
        ):
            return {
                "metric_result_ref": metric_ref,
                "evaluation_attempt_ref": attempt_ref,
                "result_role_ref": "target-root-result-document",
                "metrics": metrics,
                "metrics_hash": canonical_hash(metrics),
                "receipt": receipt,
            }
    raise OwnerConflict("target_commit_evidence_metric_invalid")


def evidence_catalog_page_metadata(
    *, total: int, catalog: tuple[dict[str, object], ...], scanned: int,
    offset: int, limit: int, question_ref: str | None,
    projections: list[dict[str, object]],
) -> dict[str, object]:
    next_offset = offset + scanned
    return {
        "total_candidates": total, "candidate_unit": "evidence_asset_role",
        "candidate_count": len(catalog),
        "scanned_count": scanned, "offset": offset, "limit": limit,
        "next_offset": next_offset if next_offset < total else None,
        "question_ref": question_ref,
        "selection": "current_question_then_recent_active_or_shared",
        "snapshot_hash": canonical_hash(list(catalog)),
        "projections": projections,
    }


def verify_plan_evidence_catalog_current_in_transaction(
    connection,
    *,
    quest_ref: str,
    evidence_catalog: list[dict[str, object]],
    expected_reference_revision: int,
    require_current: bool = True,
    require_complete: bool = True,
    selected_evidence_refs: frozenset[str] | None = None,
) -> None:
    if (
        not isinstance(expected_reference_revision, int)
        or isinstance(expected_reference_revision, bool)
        or expected_reference_revision < 0
        or not isinstance(evidence_catalog, list)
        or not all(isinstance(item, dict) for item in evidence_catalog)
        or (
            selected_evidence_refs is not None
            and not isinstance(selected_evidence_refs, frozenset)
        )
        or len(evidence_catalog) != expected_reference_revision
    ):
        raise OwnerConflict("plan_evidence_catalog_invalid")
    from sqlalchemy import text

    supplied_refs: set[str] = set()
    target_bindings: list[tuple[str, str, str, str, str, str]] = []
    for item in evidence_catalog:
        evidence_ref = item.get("evidence_ref")
        if (
            not isinstance(evidence_ref, str)
            or not evidence_ref
            or evidence_ref in supplied_refs
        ):
            raise OwnerConflict("plan_evidence_catalog_invalid")
        supplied_refs.add(evidence_ref)
        if item.get("source_kind") in GENERIC_EVIDENCE_KINDS:
            continue
        binding = item.get("source_binding", item) if "source_kind" in item else item
        if not isinstance(binding, dict):
            raise OwnerConflict("plan_evidence_catalog_invalid")
        commit_ref = binding.get("target_commit_root_ref")
        role_ref = binding.get("role_ref")
        version_ref = binding.get("asset_version_ref")
        asset_ref = binding.get("asset_ref")
        content_hash = binding.get("content_hash")
        manifest_hash = binding.get("manifest_hash")
        if (
            not isinstance(commit_ref, str)
            or not commit_ref
            or not isinstance(role_ref, str)
            or not role_ref
            or not isinstance(version_ref, str)
            or not version_ref
            or not isinstance(asset_ref, str)
            or not asset_ref
            or not isinstance(content_hash, str)
            or not content_hash
            or not isinstance(manifest_hash, str)
            or not manifest_hash
            or evidence_ref
            != deterministic_short_ref("evidence", {"target_commit_ref": commit_ref})
        ):
            raise OwnerConflict("plan_evidence_catalog_invalid")
        target_bindings.append(
            (commit_ref, role_ref, version_ref, asset_ref, content_hash, manifest_hash)
        )
    if selected_evidence_refs is not None and not selected_evidence_refs.issubset(
        supplied_refs
    ):
        raise OwnerConflict("plan_evidence_catalog_invalid")
    if not target_bindings:
        return
    current_rows: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    current_clause = ""
    if require_current:
        current_clause = """ AND (lifecycle.status = 'active' OR EXISTS (
            SELECT 1 FROM rg_formal_plan_decisions d
            JOIN rm_plan_documents p ON p.content_ref = d.plan_content_ref
                AND p.plan_document_hash = d.plan_document_hash
            JOIN rg_question_lifecycle shared ON shared.question_ref = d.question_ref
                AND shared.quest_ref = d.quest_ref
            JOIN json_each(p.plan_document_json, '$.source_bindings.selected_evidence_bindings') adopted
            WHERE d.quest_ref = g.quest_ref AND d.decision = 'accepted'
                AND shared.status = 'active'
                AND json_extract(adopted.value, '$.source_kind') = 'TargetCommit'
                AND json_extract(adopted.value, '$.source_binding.asset_version_ref') = r.version_ref
                AND json_extract(adopted.value, '$.source_binding.target_commit_root_ref') = c.commit_ref
        ))"""
    for offset in range(0, len(target_bindings), 256):
        batch = target_bindings[offset : offset + 256]
        params: dict[str, object] = {
            "quest_ref": quest_ref,
            "media_type": TARGET_COMMIT_EVIDENCE_MEDIA_TYPE,
        }
        commit_phs = []
        role_phs = []
        for idx, entry in enumerate(batch):
            params[f"commit_{idx}"] = entry[0]
            params[f"role_{idx}"] = entry[1]
            commit_phs.append(f":commit_{idx}")
            role_phs.append(f":role_{idx}")
        sql = (
            "SELECT c.commit_ref, r.role_ref, r.version_ref, "
            "r.asset_ref, r.asset_hash, r.manifest_hash, "
            "a.asset_ref AS rm_asset_ref, a.content_hash AS rm_content_hash, "
            "a.manifest_hash AS rm_manifest_hash "
            "FROM rg_target_commits c "
            "JOIN rg_targets t ON t.target_ref = c.target_ref "
            "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
            "JOIN ae_cycles cycle ON cycle.cycle_ref = g.cycle_ref AND cycle.quest_ref = g.quest_ref "
            "JOIN rg_question_lifecycle lifecycle ON lifecycle.question_ref = cycle.question_ref "
            "AND lifecycle.quest_ref = g.quest_ref "
            "JOIN rm_asset_versions a ON json_extract(a.provenance_json, '$.target_commit_root_ref') = c.commit_ref "
            "JOIN rg_asset_roles r ON r.version_ref = a.version_ref "
            "WHERE g.quest_ref = :quest_ref AND r.quest_ref = g.quest_ref "
            "AND r.role = 'evidence' AND a.media_type = :media_type "
            f"AND c.commit_ref IN ({', '.join(commit_phs)}) "
            f"AND r.role_ref IN ({', '.join(role_phs)})"
            + current_clause
        )
        for row in connection.execute(text(sql), params).mappings():
            if (
                row["asset_ref"] != row["rm_asset_ref"]
                or row["asset_hash"] != row["rm_content_hash"]
                or row["manifest_hash"] != row["rm_manifest_hash"]
            ):
                raise OwnerConflict("target_commit_evidence_binding_invalid")
            current_rows[
                (str(row["commit_ref"]), str(row["role_ref"]), str(row["version_ref"]))
            ] = (
                str(row["asset_ref"]),
                str(row["asset_hash"]),
                str(row["manifest_hash"]),
            )
    for commit_ref, role_ref, version_ref, asset_ref, content_hash, manifest_hash in target_bindings:
        if current_rows.get((commit_ref, role_ref, version_ref)) != (
            asset_ref,
            content_hash,
            manifest_hash,
        ):
            raise OwnerConflict("plan_evidence_catalog_invalid")


class TargetCommitEvidenceCatalog(TargetCommitEvidenceAuthority):
    """Expose only RM/RG evidence leaves rooted in real TargetCommits."""

    def __init__(
        self,
        research_graph: ResearchGraphInterface,
        research_memory: ResearchMemoryInterface,
    ) -> None:
        self._research_graph = research_graph
        self._research_memory = research_memory

    def query_plan_evidence_catalog(
        self, *, quest_ref: str, target_commit_refs: tuple[str, ...] | None = None,
        current_only: bool = True, role_refs: tuple[str, ...] | None = None,
    ) -> tuple[int, tuple[dict[str, object], ...]]:
        """Read exact roots, or a complete small catalog without truncation."""
        if target_commit_refs is not None:
            catalog = self._catalog_for_refs(
                quest_ref=quest_ref, target_commit_refs=target_commit_refs,
                current_only=current_only, role_refs=role_refs,
            )
        else:
            page, catalog = self.query_plan_evidence_page(quest_ref=quest_ref)
            if page["next_offset"] is not None:
                raise OwnerConflict("plan_evidence_catalog_pagination_required")
        return len(catalog), catalog

    def query_plan_evidence_page(
        self, *, quest_ref: str, question_ref: str | None = None,
        offset: int = 0, limit: int = CATALOG_LIMIT,
    ) -> tuple[dict[str, object], tuple[dict[str, object], ...]]:
        total, candidates = self._research_graph.query_target_commit_evidence_candidates(
            quest_ref=quest_ref, question_ref=question_ref, offset=offset, limit=limit
        )
        projection_by_ref: dict[str, dict[str, object]] = {}
        catalog = self._catalog_for_candidates(
            quest_ref=quest_ref, candidates=candidates, projections=projection_by_ref
        )
        # Preserve the SQL cursor when the byte budget, rather than the row
        # limit, ends this page. Never skip an unseen eligible candidate.
        by_role = {str(item["role_ref"]): item for item in catalog}
        selected = []
        projections = []
        scanned = 0
        for candidate in candidates:
            entry = by_role.get(str(candidate["role_ref"]))
            if entry is not None:
                projection = projection_by_ref[str(entry["evidence_ref"])]
                proposed = {"evidence_catalog": selected + [entry],
                            "projections": projections + [projection]}
                if len(canonical_json(proposed).encode("utf-8")) > CATALOG_MAX_BYTES:
                    if not selected:
                        raise OwnerConflict("plan_evidence_catalog_entry_too_large")
                    break
                selected.append(entry)
                projections.append(projection)
            scanned += 1
        catalog = tuple(sorted(selected, key=lambda item: str(item["evidence_ref"])))
        projections = [projection_by_ref[str(item["evidence_ref"])] for item in catalog]
        return evidence_catalog_page_metadata(
            total=total, catalog=catalog, scanned=scanned, offset=offset,
            limit=limit, question_ref=question_ref, projections=projections,
        ), catalog

    def _catalog_for_refs(
        self, *, quest_ref: str, target_commit_refs: tuple[str, ...],
        current_only: bool, role_refs: tuple[str, ...] | None = None,
    ) -> tuple[dict[str, object], ...]:
        accepted: dict[str, dict[str, object]] = {}
        offset = 0
        while True:
            total, candidates = self._research_graph.query_target_commit_evidence_candidates(
                quest_ref=quest_ref, target_commit_refs=target_commit_refs,
                current_only=current_only, role_refs=role_refs, offset=offset,
            )
            for item in self._catalog_for_candidates(quest_ref=quest_ref, candidates=candidates):
                ref = str(item["evidence_ref"])
                previous = accepted.get(ref)
                if previous is None or str(item["role_ref"]) < str(previous["role_ref"]):
                    accepted[ref] = item
            offset += len(candidates)
            if not candidates or offset >= total:
                break
        return tuple(accepted[ref] for ref in sorted(accepted))

    def _catalog_for_candidates(
        self, *, quest_ref: str, candidates: tuple[dict[str, object], ...],
        projections: dict[str, dict[str, object]] | None = None,
    ) -> tuple[dict[str, object], ...]:
        commits = {
            commit.commit_ref: commit
            for commit in self._research_graph.query_target_commits_for_quest(
                quest_ref,
                target_commit_refs=tuple(str(row["target_commit_ref"]) for row in candidates),
            )
        }
        if not candidates:
            return ()
        accepted: dict[str, dict[str, object]] = {}
        roles = self._research_graph.query_asset_roles(
            quest_ref=quest_ref,
            role="evidence",
            version_refs=tuple(str(row["version_ref"]) for row in candidates),
        )
        selected_roles = {str(row["role_ref"]) for row in candidates}
        for role in roles:
            if role.role_ref not in selected_roles:
                continue
            asset = self._research_memory.query_asset_version(role.version_ref)
            if asset is None:
                raise OwnerConflict("target_commit_evidence_asset_missing")
            provenance = asset.provenance
            root_ref = provenance.get("target_commit_root_ref")
            commit = commits.get(root_ref) if isinstance(root_ref, str) else None
            if commit is None:
                # A generic evidence role or a claimed root is not a Baseline
                # Pool member.  It remains visible through the generic Asset
                # projection, but cannot masquerade as TargetCommit evidence.
                continue
            # Work and its exact RM assets remain published and readable. The
            # catalog admits every accepted TargetCommit: measured work carries
            # its actual metrics, unmeasured work (observation, analysis,
            # negative results) is adoptable as evidence with the Agent
            # explaining basis, scope and uncertainty.
            expected_provenance = target_commit_evidence_provenance(commit)
            if any(
                provenance.get(key) != value
                for key, value in expected_provenance.items()
            ):
                continue
            if asset.media_type != TARGET_COMMIT_EVIDENCE_MEDIA_TYPE:
                continue
            materialized = self._research_memory.materialize_asset(role.version_ref)
            expected_content = canonical_json(
                target_commit_evidence_document(commit)
            ).encode("utf-8")
            if materialized.content != expected_content:
                continue
            if (
                role.asset_ref != asset.asset_ref
                or role.asset_hash != asset.content_hash
                or role.manifest_hash != asset.manifest_hash
                or role.asset_receipt != asset.receipt
            ):
                raise OwnerConflict("target_commit_evidence_binding_invalid")
            evidence_ref = deterministic_short_ref(
                "evidence", {"target_commit_ref": commit.commit_ref}
            )
            candidate = {
                "schema_ref": EVIDENCE_REF_SCHEMA_REF,
                "evidence_ref": evidence_ref,
                "asset_version_ref": asset.version_ref,
                "asset_ref": asset.asset_ref,
                "content_hash": asset.content_hash,
                "manifest_hash": asset.manifest_hash,
                "target_commit_root_ref": commit.commit_ref,
                "provenance_closure_refs": list(
                    target_commit_evidence_closure_refs(commit)
                ),
                "capabilities": list(_evidence_capabilities(commit)),
                "eligibility_token_ref": role.receipt.receipt_ref,
                "integrity_receipt_ref": asset.receipt.receipt_ref,
                "availability_receipt_ref": asset.receipt.receipt_ref,
                "currentness_receipt_ref": role.receipt.receipt_ref,
                "asset_receipt": asset.receipt.as_public_dict(),
                "role_ref": role.role_ref,
                "role_receipt": role.receipt.as_public_dict(),
            }
            previous = accepted.get(commit.commit_ref)
            if previous is None or cast(str, candidate["role_ref"]) < cast(
                str, previous["role_ref"]
            ):
                accepted[commit.commit_ref] = candidate
                if projections is not None:
                    source = next(row for row in candidates if row["role_ref"] == role.role_ref)
                    spec = json.loads(str(source["spec_json"]))
                    if canonical_hash(spec) != commit.target_spec_hash:
                        raise OwnerConflict("target_commit_evidence_spec_mismatch")
                    from meta_research.target_result_summary import project_target_result_summary

                    projections[evidence_ref] = {
                        "evidence_ref": evidence_ref,
                        "question_ref": source["question_ref"], "cycle_ref": source["cycle_ref"],
                        "target_commit_ref": commit.commit_ref,
                        "asset_version_ref": asset.version_ref, "content_hash": asset.content_hash,
                        "target_spec_hash": commit.target_spec_hash,
                        "research_summary": evidence_discovery_summary(
                            spec, _target_commit_metric_document(commit),
                            commit.closure.get("result_content", {}),
                            target_summary=project_target_result_summary(
                                self._research_graph,
                                target_ref=commit.target_ref,
                                commit_ref=commit.commit_ref,
                                commit=commit,
                                compact=True,
                            ),
                        ),
                        **({"result_disposition": commit.result_disposition}
                           if commit.result_disposition is not None else {}),
                        "exact_content_reader": "research_memory.content.read",
                    }
        catalog = tuple(
            sorted(
                accepted.values(),
                key=lambda item: cast(str, item["evidence_ref"]),
            )
        )
        return catalog

    def verify_plan_evidence_catalog(
        self,
        *,
        quest_ref: str,
        evidence_catalog: list[dict[str, object]],
        expected_reference_revision: int,
        require_current: bool = True,
        require_complete: bool = True,
        selected_evidence_refs: frozenset[str] | None = None,
    ) -> None:
        if (
            not isinstance(expected_reference_revision, int)
            or isinstance(expected_reference_revision, bool)
            or expected_reference_revision < 0
            or not isinstance(evidence_catalog, list)
            or not all(isinstance(item, dict) for item in evidence_catalog)
            or (
                selected_evidence_refs is not None
                and not isinstance(selected_evidence_refs, frozenset)
            )
        ):
            raise OwnerConflict("plan_evidence_catalog_invalid")
        if len(evidence_catalog) != expected_reference_revision:
            raise OwnerConflict("plan_evidence_catalog_invalid")
        generic = [item for item in evidence_catalog if item.get("source_kind") in GENERIC_EVIDENCE_KINDS]
        target_entries = []
        for item in evidence_catalog:
            if item.get("source_kind") in GENERIC_EVIDENCE_KINDS:
                self._generic_plan_source(quest_ref, item)
                continue
            if "source_kind" in item:
                binding = item.get("source_binding")
                if (not isinstance(binding, dict) or not _matches_adoption_binding(
                        item, target_adoption_binding(binding), quest_ref)):
                    raise OwnerConflict("plan_evidence_source_invalid")
            else:
                # This is the existing frozen discovery-page protocol, rather
                # than a second Plan adoption format.
                binding = item
            target_entries.append(binding)
        current_catalog = []
        # Bound one Owner query at a time, without limiting the adopted set.
        for offset in range(0, len(target_entries), 256):
            batch = target_entries[offset:offset + 256]
            current_catalog.extend(self._catalog_for_refs(
                quest_ref=quest_ref,
                target_commit_refs=tuple(str(item.get("target_commit_root_ref", "")) for item in batch),
                current_only=require_current,
                role_refs=tuple(str(item.get("role_ref", "")) for item in batch)))
        current_by_ref = {str(item["evidence_ref"]): item for item in current_catalog}
        supplied_refs = set()
        for item in evidence_catalog:
            evidence_ref = item.get("evidence_ref")
            expected = item.get("source_binding", item) if item.get("source_kind") not in GENERIC_EVIDENCE_KINDS else item
            if (not isinstance(evidence_ref, str) or not evidence_ref or evidence_ref in supplied_refs
                    or (item.get("source_kind") not in GENERIC_EVIDENCE_KINDS and current_by_ref.get(evidence_ref) != expected)):
                raise OwnerConflict("plan_evidence_catalog_invalid")
            supplied_refs.add(evidence_ref)
        current_by_ref.update({str(item["evidence_ref"]): item for item in generic})
        # A Plan freezes its selected page, not the entire growing Quest.
        # New candidates cannot stale a valid cut; current membership still
        # fails closed when a selected source loses eligibility after pruning.
        if require_complete and len(current_by_ref) != len(evidence_catalog):
            raise OwnerConflict("plan_evidence_catalog_invalid")
        if selected_evidence_refs is not None and not selected_evidence_refs.issubset(
            supplied_refs
        ):
            raise OwnerConflict("plan_evidence_catalog_invalid")

    def assert_evidence_catalog_current_in_transaction(
        self,
        connection,
        *,
        quest_ref: str,
        evidence_catalog: list[dict[str, object]],
        expected_reference_revision: int,
        require_current: bool = True,
        require_complete: bool = True,
        selected_evidence_refs: frozenset[str] | None = None,
    ) -> None:
        if isinstance(evidence_catalog, list):
            for item in evidence_catalog:
                if isinstance(item, dict) and item.get("source_kind") in GENERIC_EVIDENCE_KINDS:
                    self._generic_plan_source(quest_ref, item)
        verify_plan_evidence_catalog_current_in_transaction(
            connection,
            quest_ref=quest_ref,
            evidence_catalog=evidence_catalog,
            expected_reference_revision=expected_reference_revision,
            require_current=require_current,
            require_complete=require_complete,
            selected_evidence_refs=selected_evidence_refs,
        )

    def _generic_plan_source(self, quest_ref, item):
        from meta_research.research_content import adopted_source_binding
        if (not isinstance(item, dict) or item.get("source_kind") not in GENERIC_EVIDENCE_KINDS
                or not isinstance(item.get("source_ref"), str) or not item["source_ref"]):
            raise OwnerConflict("plan_evidence_source_invalid")
        source = self._research_graph.resolve_reasoning_historical_evidence_leaf(
            quest_ref=quest_ref, ref=item["source_ref"])
        if source is None:
            raise OwnerConflict("plan_evidence_source_invalid")
        expected = adopted_source_binding(
            self._research_graph, quest_ref=quest_ref, source_ref=item["source_ref"], leaf=source
        )
        if not _matches_adoption_binding(item, expected, quest_ref):
            raise OwnerConflict("plan_evidence_source_invalid")
        return source

    def resolve_plan_evidence_reuse_leaves(
        self,
        *,
        quest_ref: str,
        evidence_catalog: list[dict[str, object]],
        expected_reference_revision: int,
        evidence_reuse_set: list[dict[str, object]],
    ) -> tuple[EvidenceReuseLeaf, ...]:
        """Resolve only the exact evidence selected from a frozen Plan cut."""

        if not isinstance(evidence_reuse_set, list) or not all(
            isinstance(item, dict) for item in evidence_reuse_set
        ):
            raise OwnerConflict("plan_evidence_reuse_set_invalid")
        uses_by_ref: dict[str, list[dict[str, object]]] = {}
        for use in evidence_reuse_set:
            evidence_ref = use.get("evidence_ref")
            if not isinstance(evidence_ref, str) or not evidence_ref:
                raise OwnerConflict("plan_evidence_reuse_set_invalid")
            uses_by_ref.setdefault(evidence_ref, []).append(use)
        selected_refs = frozenset(uses_by_ref)
        if (type(expected_reference_revision) is not int
                or not isinstance(evidence_catalog, list)
                or len(evidence_catalog) != expected_reference_revision
                or any(not isinstance(item, dict) or not isinstance(item.get("evidence_ref"), str)
                       for item in evidence_catalog)
                or len({item["evidence_ref"] for item in evidence_catalog}) != len(evidence_catalog)
                or not selected_refs.issubset({item["evidence_ref"] for item in evidence_catalog})):
            raise OwnerConflict("plan_evidence_catalog_invalid")
        if not selected_refs:
            return ()

        catalog_by_ref = {
            cast(str, item["evidence_ref"]): (item["source_binding"] if item.get("source_kind") == "TargetCommit" else item)
            for item in evidence_catalog
        }
        commits = {}
        target_refs = tuple(str(catalog_by_ref[ref]["target_commit_root_ref"]) for ref in selected_refs
                            if "target_commit_root_ref" in catalog_by_ref[ref])
        for offset in range(0, len(target_refs), 256):
            commits.update({commit.commit_ref: commit
                for commit in self._research_graph.query_target_commits_for_quest(
                    quest_ref, target_commit_refs=target_refs[offset:offset + 256])})
        leaves: list[EvidenceReuseLeaf] = []
        for evidence_ref in sorted(selected_refs):
            catalog_entry = catalog_by_ref.get(evidence_ref)
            if catalog_entry is None:
                raise OwnerConflict("plan_evidence_reuse_closure_invalid")
            if catalog_entry.get("source_kind") in GENERIC_EVIDENCE_KINDS:
                source = self._generic_plan_source(quest_ref, catalog_entry)
                leaves.append(EvidenceReuseLeaf(
                    evidence_ref=evidence_ref, role=source['kind'], evidence_item_ref=source['ref'],
                    source_role_ref=None, source_variant_run_ref=None, source_evaluation_attempt_ref=None,
                    source_subject_kind=source['kind'],
                    source_subject_ref=source.get('source_subject_ref', source['ref']),
                    target_commit_ref=None, asset_version_ref=source['ref'] if source['kind']=='AssetVersion' else None,
                    evidence_catalog_entry_hash=canonical_hash(catalog_entry),
                    evidence_use_hashes=tuple(canonical_hash(use) for use in uses_by_ref[evidence_ref]),
                    evidence_asset_receipt=None, evidence_role_receipt=None,
                    formal_measurement_acceptance_receipt=None, target_commit_acceptance_receipt=None,
                    source_binding=source))
                continue
            target_commit_ref = catalog_entry.get("target_commit_root_ref")
            asset_version_ref = catalog_entry.get("asset_version_ref")
            if (
                not isinstance(target_commit_ref, str)
                or not target_commit_ref
                or not isinstance(asset_version_ref, str)
                or not asset_version_ref
            ):
                raise OwnerConflict("plan_evidence_reuse_closure_invalid")
            commit = commits.get(target_commit_ref)
            if commit is None:
                raise OwnerConflict("plan_evidence_reuse_closure_invalid")
            catalog_asset_receipt = _accepted_receipt(
                catalog_entry.get("asset_receipt"),
                error_code="plan_evidence_reuse_closure_invalid",
            )
            catalog_role_receipt = _accepted_receipt(
                catalog_entry.get("role_receipt"),
                error_code="plan_evidence_reuse_closure_invalid",
            )
            if (
                commit.receipt.issuer != "research_graph"
                or commit.receipt.kind not in {TARGET_COMMIT_RECEIPT_KIND, "target_commit"}
                or commit.receipt.subject_ref != commit.commit_ref
                or catalog_asset_receipt.issuer != "research_memory"
                or catalog_asset_receipt.subject_ref != asset_version_ref
                or catalog_role_receipt.issuer != "research_graph"
                or catalog_role_receipt.subject_ref
                != catalog_entry.get("role_ref")
                or catalog_entry.get("integrity_receipt_ref")
                != catalog_asset_receipt.receipt_ref
                or catalog_entry.get("availability_receipt_ref")
                != catalog_asset_receipt.receipt_ref
                or catalog_entry.get("eligibility_token_ref")
                != catalog_role_receipt.receipt_ref
                or catalog_entry.get("currentness_receipt_ref")
                != catalog_role_receipt.receipt_ref
            ):
                raise OwnerConflict("plan_evidence_reuse_closure_invalid")
            leaves.extend(
                self._issuer_closed_role_leaves(
                    evidence_ref=evidence_ref,
                    catalog_entry=catalog_entry,
                    uses=uses_by_ref[evidence_ref],
                    commit=commit,
                    catalog_asset_receipt=catalog_asset_receipt,
                    catalog_role_receipt=catalog_role_receipt,
                )
            )
        return tuple(leaves)

    def resolve_reasoning_target_evidence_leaves(
        self,
        *,
        quest_ref: str,
        target_commit_refs: tuple[str, ...],
    ) -> tuple[EvidenceReuseLeaf, ...]:
        """Close the exact current-Cycle TargetCommit roles without a latest read."""

        if (
            not isinstance(target_commit_refs, tuple)
            or not all(
                isinstance(value, str) and value for value in target_commit_refs
            )
            or len(target_commit_refs) != len(set(target_commit_refs))
        ):
            raise OwnerConflict("reasoning_target_evidence_closure_invalid")
        if not target_commit_refs:
            return ()
        if len(target_commit_refs) > 256:
            return tuple(
                leaf
                for offset in range(0, len(target_commit_refs), 256)
                for leaf in self.resolve_reasoning_target_evidence_leaves(
                    quest_ref=quest_ref, target_commit_refs=target_commit_refs[offset:offset + 256]
                )
            )
        catalog = self._catalog_for_refs(
            quest_ref=quest_ref, target_commit_refs=target_commit_refs, current_only=False
        )
        catalog_by_commit = {
            cast(str, value["target_commit_root_ref"]): value
            for value in catalog
        }
        commits = {
            commit.commit_ref: commit
            for commit in self._research_graph.query_target_commits_for_quest(
                quest_ref, target_commit_refs=target_commit_refs
            )
        }
        leaves: list[EvidenceReuseLeaf] = []
        for target_commit_ref in target_commit_refs:
            commit = commits.get(target_commit_ref)
            catalog_entry = catalog_by_commit.get(target_commit_ref)
            if commit is None:
                raise OwnerConflict("reasoning_target_evidence_closure_invalid")
            if catalog_entry is None:
                raise OwnerConflict("reasoning_target_evidence_closure_invalid")
            asset_receipt = _accepted_receipt(
                catalog_entry.get("asset_receipt"),
                error_code="reasoning_target_evidence_closure_invalid",
            )
            role_receipt = _accepted_receipt(
                catalog_entry.get("role_receipt"),
                error_code="reasoning_target_evidence_closure_invalid",
            )
            if (
                asset_receipt.issuer != "research_memory"
                or asset_receipt.subject_ref
                != catalog_entry.get("asset_version_ref")
                or role_receipt.issuer != "research_graph"
                or role_receipt.subject_ref != catalog_entry.get("role_ref")
                or catalog_entry.get("integrity_receipt_ref")
                != asset_receipt.receipt_ref
                or catalog_entry.get("availability_receipt_ref")
                != asset_receipt.receipt_ref
                or catalog_entry.get("eligibility_token_ref")
                != role_receipt.receipt_ref
                or catalog_entry.get("currentness_receipt_ref")
                != role_receipt.receipt_ref
            ):
                raise OwnerConflict("reasoning_target_evidence_closure_invalid")
            leaves.extend(
                self._issuer_closed_role_leaves(
                    evidence_ref=cast(str, catalog_entry["evidence_ref"]),
                    catalog_entry=catalog_entry,
                    uses=[],
                    commit=commit,
                    catalog_asset_receipt=asset_receipt,
                    catalog_role_receipt=role_receipt,
                )
            )
        return tuple(leaves)

    def _issuer_closed_role_leaves(
        self,
        *,
        evidence_ref: str,
        catalog_entry: dict[str, object],
        uses: list[dict[str, object]],
        commit: TargetCommit,
        catalog_asset_receipt: AcceptanceReceipt,
        catalog_role_receipt: AcceptanceReceipt,
    ) -> tuple[EvidenceReuseLeaf, ...]:
        """Re-read RM/RG roles from the exact committed Attempt.

        Native TargetCommit v3 stores the exact result manifest and selected
        Attempt.  RG's public role query independently revalidates every RM
        AssetVersion receipt; the formal metric query independently revalidates
        the measurement receipt.  Root commits without per-role RG acceptance
        remain metric-only instead of manufacturing diagnostic role receipts.
        """

        error_code = "plan_evidence_reuse_closure_invalid"
        metric_document = _target_commit_metric_document(commit)
        if metric_document is None:
            # Unmeasured accepted work is adoptable as evidence: the citation
            # identity is the TargetCommit itself, grounded on the exact RM
            # evidence asset and the RG role/commit receipts.  No EvaluationAttempt
            # or measurement receipt is manufactured.
            variant_run_ref = None
            formal = self._research_graph.query_target_formal_results(commit.target_ref)
            for item in formal:
                run = item.get("variant_run")
                if isinstance(run, dict) and run.get("variant_run_ref"):
                    variant_run_ref = cast(str, run["variant_run_ref"])
                    break
            if variant_run_ref is None:
                raise OwnerConflict("target_formal_entity_missing")
            return (
                EvidenceReuseLeaf(
                    evidence_ref=evidence_ref,
                    role="WorkProduct",
                    evidence_item_ref=commit.commit_ref,
                    source_role_ref=cast(str, catalog_entry["role_ref"]),
                    source_variant_run_ref=variant_run_ref,
                    source_evaluation_attempt_ref=None,
                    source_subject_kind="VariantRun",
                    source_subject_ref=variant_run_ref,
                    target_commit_ref=commit.commit_ref,
                    asset_version_ref=cast(
                        str, catalog_entry["asset_version_ref"]
                    ),
                    evidence_catalog_entry_hash=canonical_hash(catalog_entry),
                    evidence_use_hashes=tuple(
                        canonical_hash(use) for use in uses
                    ),
                    evidence_asset_receipt=catalog_asset_receipt,
                    evidence_role_receipt=catalog_role_receipt,
                    formal_measurement_acceptance_receipt=None,
                    target_commit_acceptance_receipt=commit.receipt,
                ),
            )
        metric_result_ref = metric_document.get("metric_result_ref")
        if (
            not isinstance(metric_result_ref, str)
            or not metric_result_ref
            or metric_document.get("evaluation_attempt_ref")
            != commit.evaluation_attempt_ref
        ):
            raise OwnerConflict(error_code)
        formal_receipt = _accepted_receipt(
            metric_document.get("receipt"), error_code=error_code
        )
        if (
            formal_receipt.issuer != "research_graph"
            or formal_receipt.kind != "formal_measurement_acceptance"
            or formal_receipt.subject_ref != commit.evaluation_attempt_ref
        ):
            raise OwnerConflict(error_code)

        accepted_measurement = commit.closure.get("accepted_measurement")
        variant_run_ref = (
            accepted_measurement.get("variant_run_ref")
            if isinstance(accepted_measurement, dict)
            else commit.target_run_ref
        )
        if not isinstance(variant_run_ref, str) or not variant_run_ref:
            raise OwnerConflict(error_code)

        common = {
            "evidence_ref": evidence_ref,
            "source_variant_run_ref": variant_run_ref,
            "source_evaluation_attempt_ref": commit.evaluation_attempt_ref,
            "target_commit_ref": commit.commit_ref,
            "evidence_catalog_entry_hash": canonical_hash(catalog_entry),
            "evidence_use_hashes": tuple(canonical_hash(use) for use in uses),
            "formal_measurement_acceptance_receipt": formal_receipt,
            "target_commit_acceptance_receipt": commit.receipt,
        }

        if commit.closure.get("schema_ref") != (
            "meta-research/target-commit-closure/v3"
        ):
            return (
                EvidenceReuseLeaf(
                    **common,
                    role="MetricResult",
                    evidence_item_ref=metric_result_ref,
                    source_role_ref=cast(str, catalog_entry["role_ref"]),
                    source_subject_kind="EvaluationAttempt",
                    source_subject_ref=commit.evaluation_attempt_ref,
                    asset_version_ref=cast(
                        str, catalog_entry["asset_version_ref"]
                    ),
                    evidence_asset_receipt=catalog_asset_receipt,
                    evidence_role_receipt=catalog_role_receipt,
                ),
            )

        metric = self._research_graph.query_target_formal_metric_result(
            commit.evaluation_attempt_ref
        )
        if metric is None or metric.as_public_dict() != metric_document:
            raise OwnerConflict(error_code)
        roles = self._research_graph.query_target_measurement_asset_roles(
            commit.evaluation_attempt_ref
        )
        manifest = commit.closure.get("result_manifest")
        manifest_entries = (
            manifest.get("entries") if isinstance(manifest, dict) else None
        )
        measurement_attempt = commit.closure.get("measurement_attempt")
        selected_checkpoints = (
            measurement_attempt.get("checkpoint_role_refs")
            if isinstance(measurement_attempt, dict)
            else None
        )
        if (
            not isinstance(manifest_entries, list)
            or not isinstance(selected_checkpoints, list)
            or metric.result_role_ref
            != (
                measurement_attempt.get("result_role_ref")
                if isinstance(measurement_attempt, dict)
                else None
            )
        ):
            raise OwnerConflict(error_code)

        result_role = next(
            (role for role in roles if role.role_ref == metric.result_role_ref),
            None,
        )
        if result_role is None or result_role.role != "result_content":
            raise OwnerConflict(error_code)
        _require_manifest_role_binding(
            manifest_entries, result_role, error_code=error_code
        )

        result: list[EvidenceReuseLeaf] = [
            EvidenceReuseLeaf(
                **common,
                role="MetricResult",
                evidence_item_ref=metric_result_ref,
                source_role_ref=result_role.role_ref,
                source_subject_kind="EvaluationAttempt",
                source_subject_ref=commit.evaluation_attempt_ref,
                asset_version_ref=result_role.binding.version_ref,
                evidence_asset_receipt=result_role.binding.receipt,
                evidence_role_receipt=result_role.receipt,
            )
        ]
        role_names = {
            "checkpoint_artifact": "CheckpointArtifact",
            "log_asset": "LogAsset",
            "analysis_asset": "AnalysisAsset",
        }
        diagnostic_roles = sorted(
            (role for role in roles if role.role in role_names),
            key=lambda role: (
                ("checkpoint_artifact", "log_asset", "analysis_asset").index(
                    role.role
                ),
                role.ordinal,
                role.role_ref,
            ),
        )
        for role in diagnostic_roles:
            if role.role == "checkpoint_artifact":
                if role.role_ref not in selected_checkpoints:
                    continue
                subject_kind = "VariantRun"
                if role.subject_ref != variant_run_ref:
                    raise OwnerConflict(error_code)
            else:
                _require_manifest_role_binding(
                    manifest_entries, role, error_code=error_code
                )
                subject_kind = "EvaluationAttempt"
                if role.subject_ref != commit.evaluation_attempt_ref:
                    raise OwnerConflict(error_code)
            result.append(
                EvidenceReuseLeaf(
                    **common,
                    role=cast(
                        str, role_names[role.role]
                    ),  # runtime value is closed above
                    evidence_item_ref=role.role_ref,
                    source_role_ref=role.role_ref,
                    source_subject_kind=cast(str, subject_kind),
                    source_subject_ref=role.subject_ref,
                    asset_version_ref=role.binding.version_ref,
                    evidence_asset_receipt=role.binding.receipt,
                    evidence_role_receipt=role.receipt,
                )
            )
        return tuple(result)


def _require_manifest_role_binding(
    manifest_entries: list[object],
    role: AcceptedExperimentAssetRole,
    *,
    error_code: str,
) -> None:
    """Match an RG role to the exact RM binding frozen in the commit manifest."""

    expected_receipt = {
        key: value
        for key, value in role.binding.receipt.as_public_dict().items()
        if key != "status"
    }
    matches = [
        entry
        for entry in manifest_entries
        if isinstance(entry, dict)
        and entry.get("role") == role.role
        and isinstance(entry.get("binding"), dict)
        and cast(dict[str, object], entry["binding"]).get("asset_ref")
        == role.binding.asset_ref
        and cast(dict[str, object], entry["binding"]).get("version_ref")
        == role.binding.version_ref
        and cast(dict[str, object], entry["binding"]).get("content_hash")
        == role.binding.content_hash
        and cast(dict[str, object], entry["binding"]).get("manifest_hash")
        == role.binding.manifest_hash
        and cast(dict[str, object], entry["binding"]).get("receipt")
        == expected_receipt
    ]
    if len(matches) != 1:
        raise OwnerConflict(error_code)


def _accepted_receipt(value: object, *, error_code: str) -> AcceptanceReceipt:
    fields = {
        "status",
        "issuer",
        "kind",
        "receipt_ref",
        "subject_ref",
        "payload_hash",
    }
    if (
        not isinstance(value, dict)
        or set(value) != fields
        or value.get("status") != "accepted"
        or any(
            not isinstance(value.get(field), str) or not value[field]
            for field in fields - {"status"}
        )
    ):
        raise OwnerConflict(error_code)
    return AcceptanceReceipt(
        issuer=cast(str, value["issuer"]),
        kind=cast(str, value["kind"]),
        receipt_ref=cast(str, value["receipt_ref"]),
        subject_ref=cast(str, value["subject_ref"]),
        payload_hash=cast(str, value["payload_hash"]),
    )
