# Source evidence

> **Conditional reference — skip during standard first-time initial understanding.** Read only when performing a `reassessment` against a prior basis.

## Citations and coverage

- Registered server references are persistent read-only entrances directly accessible on the host at `source.absolute_path` (and optionally via `research_workspace.materials.discover` and `research_workspace.materials.read` through `tools.call`).
- **Two schema shapes**:
  - **First-time lightweight reconnaissance**: `sources[]` uses `{material_key, location}` (no `witness_ref`), `coverage[]` uses `{material_key, kind, unread_description}` (no `read_ranges`), and `selection` is omitted.
  - **`reassessment.additions`**: `sources[]` and `coverage[].read_ranges[]` use `{witness_ref, location}` (where `witness_ref` is an MCP `witness_ref` returned by `research_workspace.materials.read`, a registered `reference_ref`, or `host:<reference_ref>`), `coverage[]` requires `read_ranges`, and `selection` is required (`[]` by default).
- For statements derived only from the user's brief or describing unstarted work or gaps, leave `sources: []`—never invent unregistered IDs or put `quest_init_...` into `sources`.
- `coverage` has at most **one entry per registered `material_key`** (matching the exact `reference_ref`; never duplicate a `material_key`). A directory is always `partial` or `unread` (never `read`). Use `read` only for a `file` reference whose full content was read.

## Reassessment and inherited evidence

- Applies only when `reassessment` is supplied in the task payload. Read only the changed or affected materials—do not re-read unchanged directories.
- Provide a non-empty `change_assessment` summarizing what changed (and what stayed valid) relative to the supplied `predecessor`, and cover every prior statement exactly once in `decisions` (with `applicable_conditions` and concise `explanation` on each decision):
  - `retain`: preserves the prior statement's text, kind, conditions, and citations; requires `replacement_refs: []` and `creation_limit: "none"`.
  - `replace`: requires non-empty `replacement_refs` naming new statement `ref`s in `additions` and `creation_limit: "none"`.
  - `needs_recheck` / `out_of_scope`: requires `replacement_refs: []`, non-empty `affected_scope`, and `creation_limit` in `{"required_first_question", "future_research"}` (never `"none"`).
- Put only genuinely new statements in `additions` (every new statement `ref` must be distinct from all prior statement `ref`s), complete current `coverage` (one entry per registered `material_key`), and genuinely new `selection` entries.
- **Preserving prior citations and selections**:
  - Host-direct citations on unchanged mounted references (listed in `host_cited_references`) do not require `inherited_evidence` entries; keep those citations in `additions.coverage` (`partial` or `read`) rather than marking the reference `unread`.
  - For prior MCP witnesses from `evidence_facts`, list each inherited `witness_ref` at most once in `inherited_evidence`: use `live_source` (`selected_material_key=null`) when eligible for current reuse, or `managed_history` (naming an exact `selected_material_key` also listed in `inherited_selection_keys`) only for historical support. Never emit both kinds for the same witness; `managed_history` never counts as current read coverage.
  - Reuse prior formally retained files via `inherited_selection_keys` instead of adding them again to `additions.selection`.

## Explicit custody selection (`reassessment.additions.selection` only)

- First-time lightweight reconnaissance omits `selection`. During `reassessment`, leave `additions.selection: []` by default—after creation is accepted, mounted server materials remain persistently readable throughout the Quest via `Mounted server materials`, DeepFetch scope, and the Quest human-interaction materials view (unless hidden by the user). Do not copy or ingest files unless formally retaining a specific artifact.
- Only populate `additions.selection` if the user explicitly asks to formally retain a specific new file or artifact during reassessment:
  - `OriginalFile`: `{kind: "original_file", reference_ref, path, observation_ref}`
  - `WorkFile`: `{kind: "work_file", work_ref, path, trial_ref}` (using the execution binding's `work_ref`, path relative to `execution.work_directory`, and `trial_ref` = copy `effect_key` or `null`).
  - Choose `custody` = `managed` (RM stores an independent exact copy) or `linked_local` (RM retains a readable locator for the exact version and reports later drift), plus a concise `reason`.
- If `research_workspace.materials.copy` (for files up to 8 MiB) terminates with an unknown outcome, reconcile it via `effects.reconcile` with `operation_id="research_workspace.materials.copy"` and the same `effect_id`.
- Formal custody applies only to selected content and never manufactures Cycle `Run` or `Evaluation` provenance. A reference into a research Session's temporary workspace follows the [handoff lifetime](../../references/materials-and-custody.md#交接与工作区收尾); registration does not make that directory permanent.

## Minimal Valid Reassessment Example

<!-- gate-c: first_creation_reassessment -->
```json
{
  "predecessor": {
    "basis_ref": "creation_basis_prev01",
    "basis_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "kind": "prepared"
  },
  "change_assessment": "Updated calibration script requires replacing prior claim c1; README remains unchanged.",
  "decisions": [
    {
      "prior_statement_ref": "c1",
      "disposition": "replace",
      "explanation": "Re-read updated script; previous calibration threshold changed.",
      "applicable_conditions": ["Room-temperature calibration only."],
      "affected_scope": "calibration_threshold",
      "creation_limit": "none",
      "replacement_refs": ["c1-rev2"]
    }
  ],
  "additions": {
    "material_composition": [],
    "work_already_done": [],
    "claims_and_conditions": [
      {
        "ref": "c1-rev2",
        "text": "Updated calibration threshold is 0.92 under room-temperature runs.",
        "kind": "reported_work",
        "conditions": ["Room-temperature calibration only."],
        "sources": [
          {
            "witness_ref": "ref_example_01",
            "location": "calibrate.py:1-15"
          }
        ]
      }
    ],
    "conflicts": [],
    "gaps": [],
    "unfinished_questions": [],
    "coverage": [
      {
        "material_key": "ref_example_01",
        "kind": "partial",
        "read_ranges": [
          {
            "witness_ref": "ref_example_01",
            "location": "calibrate.py:1-15"
          }
        ],
        "unread_description": "Remaining data files stay unread until Cycle 1."
      }
    ],
    "selection": []
  },
  "inherited_evidence": [],
  "inherited_selection_keys": [],
  "literature_decisions": []
}
```
