"""Shared immutable selection contracts for Dataset and Environment indexes."""
from __future__ import annotations

from sqlalchemy import text

from meta_research.content_selection import ContentSelection, selection_path
from meta_research.dataset_contract import dataset_asset_binding
from meta_research.owners.common import (
    AcceptanceReceipt,
    AcceptedAssetBinding,
    OwnerConflict,
    deterministic_short_ref,
)
from meta_research.research_pagination import canonical_reader, with_reader_quest


def content_selection_ref(selection):
    value = selection.as_dict() if isinstance(selection, ContentSelection) else ContentSelection.from_dict(selection).as_dict()
    return deterministic_short_ref("content_selection", value)


def selection_readers(record, source_ref):
    return {"selection_readers": [{"selection_ref": content_selection_ref(value),
        "selection": value, "reader": canonical_reader("research_memory.content.read", {
            "source_ref": source_ref,
            "version_ref": value["asset_binding"]["version_ref"],
            "selection_path": value["path"]})} for value in record["selections"]]}


def public_selection_items(selections):
    """Project authoritative selections to minimal agent-facing ``{version_ref, path}`` items."""
    items = []
    for value in selections or ():
        binding = value.get("asset_binding") if isinstance(value, dict) else None
        if isinstance(binding, dict) and isinstance(binding.get("version_ref"), str):
            items.append({"version_ref": binding["version_ref"], "path": value.get("path")})
        elif isinstance(value, dict) and isinstance(value.get("version_ref"), str):
            items.append({"version_ref": value["version_ref"], "path": value.get("path")})
    return items


def public_selection_readers(record, *, source_quest_ref=None):
    """Strip 10-field asset_binding / 64-hex hashes from MCP-visible selection_readers."""
    readers = []
    for entry in record.get("selection_readers") or ():
        raw_sel = entry.get("selection")
        if isinstance(raw_sel, dict) and isinstance(raw_sel.get("asset_binding"), dict):
            sel_view = {
                "version_ref": raw_sel["asset_binding"]["version_ref"],
                "path": raw_sel.get("path"),
            }
        elif isinstance(raw_sel, dict) and isinstance(raw_sel.get("version_ref"), str):
            sel_view = {"version_ref": raw_sel["version_ref"], "path": raw_sel.get("path")}
        else:
            continue
        reader = entry.get("reader")
        if source_quest_ref is not None and isinstance(reader, dict):
            reader = with_reader_quest(reader, source_quest_ref)
        elif isinstance(reader, dict):
            reader = dict(reader)
        readers.append({
            "selection_ref": entry["selection_ref"],
            "selection": sel_view,
            "reader": reader,
        })
    return readers


def parse_selection_inputs(values, *, min_items: int = 0, max_items: int = 256):
    """Accept minimal ``{version_ref, path?}`` (or internal ContentSelection) only.

    Rejects legacy 10-field ``asset_binding`` payloads so zero 64-hex hashes cross
    the registration boundary.
    """
    if not isinstance(values, (list, tuple)) or not (min_items <= len(values) <= max_items):
        raise OwnerConflict("resource_selections_invalid")
    parsed = []
    for value in values:
        if isinstance(value, ContentSelection):
            parsed.append(value)
            continue
        if not isinstance(value, dict):
            raise OwnerConflict("resource_selections_invalid")
        if "version_ref" not in value or not set(value).issubset({"version_ref", "path"}):
            raise OwnerConflict("resource_selections_invalid")
        version_ref = value["version_ref"]
        if (
            not isinstance(version_ref, str)
            or not version_ref.strip()
            or version_ref != version_ref.strip()
            or "\x00" in version_ref
            or len(version_ref.encode("utf-8")) > 1024
        ):
            raise OwnerConflict("resource_selections_invalid")
        parsed.append((version_ref, selection_path(value.get("path"))))
    return parsed


def resolve_selection_inputs(
    graph,
    values,
    *,
    quest_ref: str | None,
    min_items: int = 0,
    max_items: int = 256,
):
    """Recover authoritative RM bindings gate-behind from minimal ``{version_ref, path?}`` inputs."""
    parsed = parse_selection_inputs(values, min_items=min_items, max_items=max_items)
    resolved_selections: list[ContentSelection] = []
    binding_cache: dict[str, AcceptedAssetBinding] = {}
    for item in parsed:
        if isinstance(item, ContentSelection):
            binding = item.asset_binding
            if quest_ref is not None:
                binding = graph.verify_asset_quest_scope(binding.version_ref, quest_ref=quest_ref)
            resolved_selections.append(ContentSelection(binding, item.path))
            continue
        version_ref, path = item
        binding = binding_cache.get(version_ref)
        if binding is None:
            if quest_ref is not None:
                binding = graph.verify_asset_quest_scope(version_ref, quest_ref=quest_ref)
            else:
                with graph._database.read_snapshot() as connection:
                    asset = connection.execute(
                        text("SELECT * FROM rm_asset_versions WHERE version_ref = :ref"),
                        {"ref": version_ref},
                    ).first()
                if asset is None:
                    raise OwnerConflict("asset_quest_scope_invalid")
                binding = AcceptedAssetBinding(
                    asset_ref=asset.asset_ref,
                    version_ref=asset.version_ref,
                    content_hash=asset.content_hash,
                    manifest_hash=asset.manifest_hash,
                    receipt=AcceptanceReceipt(
                        issuer="research_memory",
                        kind=asset.acceptance_kind,
                        receipt_ref=asset.receipt_ref,
                        subject_ref=asset.version_ref,
                        payload_hash=asset.receipt_hash,
                    ),
                )
            binding_cache[version_ref] = binding
        resolved_selections.append(ContentSelection(binding, path))
    return resource_selections(resolved_selections)


def resource_selections(values, *, asset_bindings=None):
    """Normalize logical selections and derive their retained parent dependencies."""
    if not isinstance(values, (list, tuple)) or len(values) > 256:
        raise OwnerConflict("resource_selections_invalid")
    selections, parents = {}, {}
    for value in values:
        selection = value if isinstance(value, ContentSelection) else ContentSelection.from_dict(value)
        binding = selection.asset_binding
        prior = parents.get(binding.version_ref)
        if prior is not None and prior != binding:
            raise OwnerConflict("resource_selection_parent_conflict")
        parents[binding.version_ref] = binding
        selections[(binding.version_ref, selection.path)] = selection
    bindings = [parents[key] for key in sorted(parents)]
    if asset_bindings is not None:
        if not isinstance(asset_bindings, (list, tuple)):
            raise OwnerConflict("resource_selection_parent_conflict")
        supplied = [dataset_asset_binding(value) for value in asset_bindings]
        if sorted(supplied, key=lambda item: item.version_ref) != bindings:
            raise OwnerConflict("resource_selection_parent_conflict")
    ordered = sorted(selections.values(), key=lambda item: (item.asset_binding.version_ref, item.path or ""))
    return ordered, bindings


def verify_resource_selections(verifier, values, *, asset_bindings, current=False):
    selections, _ = resource_selections(values, asset_bindings=asset_bindings)
    verifier.describe_selections(selections, current=current)
    return selections


def index_resource_selections(connection, resource_kind, resource_ref, values):
    """Store lookup hints atomically with the receipt-bound resource record."""
    for value in values:
        connection.execute(text("INSERT INTO rg_resource_selections "
            "(selection_ref, resource_kind, resource_ref) VALUES (:selection, :kind, :resource)"),
            {"selection": content_selection_ref(value), "kind": resource_kind, "resource": resource_ref})
