---
name: first-creation
description: Fast preliminary scan of user-provided materials for initial Quest creation, plus conditional workflows for reassessment, literature synthesis, and manual Question drafting under host-direct-v1.
---

# Understand existing work

Initial creation understanding is a **fast preliminary scan (target 1–2 minutes)** to draft a sound first Question and steer DeepFetch—never an exhaustive audit. Deep code reading, data unpacking, and experimental verification belong to Cycle 1 formal research.

## 1. Preliminary Scan Boundary (Initial Creation vs Cycle 1)

- **Default read boundary**: Run a shallow top-level directory listing (`ls` or `find -maxdepth 2`) and read entry documentation (`README*`, `task_description*`, short overview notes or manifests). Stop as soon as you know what materials exist, what work is already done, and what key constraints or gaps matter for Question 1 and DeepFetch.
- **Explicitly deferred to Cycle 1**: Do **not** read implementation source code line-by-line or run heavy test/verification pipelines. You may shallowly peek at binaries, PDFs, or Word documents if helpful for orientation, and record unread code/data directories concisely in `materials[].unread_scope` before stopping.
- **Narrow exception**: Only peek at 1–2 key entry files if a mounted directory has no README or overview notes at all, or if an entry document directly contradicts the user's stated goal.

## 2. Subagent & Session Discipline

- Complete preparation directly in this single session—never split into legacy parent/child or forked synthesis trees.
- **Never spawn a subagent just to read Skill or reference docs**—this `SKILL.md` is self-contained for standard first-time initial understanding.
- For a **single mounted directory or small file set**, finish directly in the main thread; do **not** delegate duplicate inspection of the same directory or files to subagents.
- Only spawn subagents when **multiple independent large material sources** are mounted, assigning strictly disjoint paths so the main thread and subagents never read the same files twice.

## 3. Clean Output Contract (`host-direct-v1`)

- **Host-direct access**: Mounted server materials are directly readable on the host at `source.absolute_path` under the active `host-direct-v1` capability grant (no OS `chroot` sandbox). Standard first-time initial understanding reads mounted materials in place and returns a concise 3-block `MaterialUnderstanding` summary—mounted paths remain persistently readable throughout the Quest after creation is accepted. Native read-only Shell commands (`ls`, `find`, `head`, `sed`, etc.) and file tools are directly usable even though not listed in the MCP catalog; Companion runtime keeps `web_search="live"`, though initial creation focuses on understanding user materials and leaves systematic literature search to Step 2 DeepFetch.
- **No unnecessary copying or custody**: Only use `research_workspace.materials.copy` when explicitly needed; if a copy call ends with an unknown outcome, reconcile it with `effects.reconcile` passing `operation_id="research_workspace.materials.copy"` and the exact same `effect_id` instead of blindly retrying. Never pass `expected_basis_hash` or any 64-hex hash parameter to scoped basis reader tools.
- **3-block `MaterialUnderstanding`**:
  - `materials[]`: one entry per mounted `material_key` using the short alias (`M1`, `M2`, ...) from `mounted_references_summary`, with `{material_key, summary, read_status ("read"|"partial"|"unread"), unread_scope}`.
  - `key_findings[]` (may be `[]`): `{text, kind ("observed"|"inferred"), sources: [{material_key, location}]}` with natural `location` strings.
  - `gaps_and_conflicts[]` (may be `[]`): `{text, sources: [{material_key, location}]}`.
- **DeepFetch literature synthesis (`first-question-synthesis`)**: When drafting Question 1 with an accepted literature snapshot, return a **lightweight literature delta** (`search_assessment` plus required `corrections[]`—pass `[]` if none apply, and `[]` is mandatory when `completion == "honest_empty"`; each correction uses `{subject, disposition, explanation, material_keys, citations[{paper_id, locator}]}` with short aliases `M1`/`M2` or `[]` and clean `paper_id`) rather than rewriting the prepared 3-block understanding.

## 4. Explaining Preparation to the Human

- Explain findings and preparation choices in connected, everyday language: what materials and literature support the starting point, what gaps or caveats remain, and why the proposed problem framing fits the user's goal.
- Keep every technical reference, file path, and citation strictly grounded in observed outputs.

## 5. Conditional References (Skip During Standard First-Time Initial Understanding)

- **CONDITIONAL — skip during standard first-time initial understanding**: Read [Creation Context Contract](references/context-contract.md) only for pre-Quest boundary details or when working inside the [Manual Question drafting window](references/context-contract.md#manual-question-drafting-window).
- **CONDITIONAL — skip during standard first-time initial understanding**: Read [Source Evidence](references/source-evidence.md) only when performing a `reassessment` against a prior basis.
- **CONDITIONAL — skip during standard first-time initial understanding**: Read [Literature Corrections](references/literature-corrections.md) only when drafting with an accepted `literature_snapshot` or handling inherited literature during reassessment.
