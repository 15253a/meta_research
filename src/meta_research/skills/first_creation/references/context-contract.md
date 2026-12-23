# Creation Context & Drafting Contracts

> **Conditional reference — skip during standard first-time initial understanding.** Read only for pre-Quest boundary details, single-session synthesis rules, or manual Question drafting inside an existing Quest.

This contract defines the inputs, inheritance boundaries, and output expectations for Quest initialization and manual Question drafting under `host-direct-v1`.

## 1. Creation Operation Scope (`host-direct-v1`)

- Creation inspection and material copying operate directly on the host under the active creation operation grant (`host-direct-v1` capability binding—not an OS `chroot` sandbox or separate "protected environment").
- Pre-Quest initialization has `quest_ref = null`: Quest-level Research Graph readers/writers, human-interaction readers/requests, human guidance, and Research Memory asset tools are statically unavailable. When materials are attached, only the creation material and reconciliation channel (`research_workspace.materials.discover`, `research_workspace.materials.read`, `research_workspace.materials.copy`, `effects.reconcile`, `tools.catalog.page`, `tools.contracts.read`—plus conditional scoped basis/content readers when a sealed basis or literature snapshot is bound) is opened; when no materials are attached, there is no MCP connection at all. Ground statements in observed mounted materials, explicit `creation_basis` context, and the user's brief.
- Unknown-outcome `research_workspace.materials.copy` calls must be checked via `effects.reconcile` with `operation_id="research_workspace.materials.copy"` and the same `effect_id`.

## 2. First-Question synthesis (single session)

- Run initial context synthesis, literature triage, and Question Proposal preparation in one cohesive session—no legacy parent/child session splitting or forked child synthesis flow.
- When drafting with an accepted `literature_snapshot`, return the five Question fields plus a lightweight literature delta (`search_assessment` + required `corrections[]`, passing `[]` if none apply and mandatory `[]` when `completion == "honest_empty"`) instead of rewriting the prepared 3-block understanding; a direct route without new literature returns `revision = null`.
- Keep provenance clean: external user files and baseline descriptions are starting inputs, never fabricated Cycle `Run` or `Evaluation` records.

## 3. Minimal Valid Initial Understanding Example

<!-- gate-c: first_creation_understanding -->
```json
{
  "materials": [
    {
      "material_key": "M1",
      "summary": "Mounted repository provides README.md describing the baseline calibration pipeline.",
      "read_status": "partial",
      "unread_scope": "Inspected README.md only; implementation scripts and data files remain unread."
    }
  ],
  "key_findings": [
    {
      "text": "Baseline calibration pipeline is documented in README.md.",
      "kind": "observed",
      "sources": [
        {
          "material_key": "M1",
          "location": "README.md:1-20"
        }
      ]
    }
  ],
  "gaps_and_conflicts": [
    {
      "text": "No cross-condition evaluation has been executed yet.",
      "sources": []
    }
  ]
}
```

## Manual Question drafting window

- In `manual_question_creation` inside an existing Quest, `drafting_context` inherits `quest_goal`, `quest_completion_criteria`, confirmed Seed (`confirmed_seed`), `current_submitted_proposal`, and optional `draft_fields` / `creation_basis` / `literature_snapshot`. This window has no Quest-level Research Graph tools, no Quest-level human-interaction reading tool, and no Quest-level `Mounted server materials`: when no manual-window materials are attached, there is no MCP connection at all; when manual-window materials are attached, the narrow creation channel (`research_workspace.materials.discover`, `research_workspace.materials.read`, `research_workspace.materials.copy`, `effects.reconcile`, plus scoped basis/literature readers when `creation_basis` or `literature_snapshot` is bound) and direct host mount paths are available.
- When generating or rewriting a five-field `Proposal` (`title`, `objective`, `completion_criteria`, `background`, `scope_and_constraints`), return the native structured object `{"reply": "<short summary>", "proposal": {...}}` (plus `"revision"` when manual-window materials and a DeepFetch `literature_snapshot` are both present) — do **not** escape the proposal JSON as a string inside `reply`. Formal creation happens only when the human confirms submission. The three required fields (`title`, `objective`, `completion_criteria`) must be concrete non-empty non-placeholder strings (rejecting `unknown`, `not_applicable`, `not applicable`, `n/a`, `na`, `tbd`, `none`, `null`, `-`, `无`, `暂无`, `待定`, `略`); `background` and `scope_and_constraints` are optional strings and may be `""` when unnecessary.
- Keep edits faithful to human-stated constraints and existing verified literature; if the human asks to explore a new tangent, make the scope shift explicit rather than silently rewriting prior accepted conclusions.
