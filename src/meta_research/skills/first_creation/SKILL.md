---
name: first-creation
description: Fast preliminary scan of user-provided materials for initial Quest creation, plus conditional workflows for reassessment, literature synthesis, and manual Question drafting under host-direct-v1.
---

# Understand existing work

Initial creation understanding is a **fast preliminary scan (target 1–2 minutes)** to draft a sound first Question and steer DeepFetch—never an exhaustive audit. Deep code reading, data unpacking, and experimental verification belong to Cycle 1 formal research.

## 1. Preliminary Scan Boundary (Initial Creation vs Cycle 1)

- **Default read boundary**: Run a shallow top-level directory listing (`ls` or `find -maxdepth 2`) and read entry documentation (`README*`, `task_description*`, short overview notes or manifests). Stop as soon as you know what materials exist, what work is already done, and what key constraints or gaps matter for Question 1 and DeepFetch.
- **Explicitly deferred to Cycle 1**: Do **not** read implementation source code line-by-line, do **not** unpack or inspect binary/data file internals (`.npz`, `.pt`, `.h5`, checkpoints, or large `.csv` tables), do **not** inspect third-party library source code, and do **not** debug script path quirks or run Python test/inspection scripts. Record unread code and data directories concisely in `coverage.unread_description` and stop.
- **Narrow exception**: Only peek at 1–2 key entry files if a mounted directory has no README or overview notes at all, or if an entry document directly contradicts the user's stated goal.

## 2. Subagent & Session Discipline

- Complete preparation directly in this single session—never split into legacy parent/child or forked synthesis trees.
- **Never spawn a subagent just to read Skill or reference docs**—this `SKILL.md` is self-contained for standard first-time initial understanding.
- For a **single mounted directory or small file set**, finish directly in the main thread; do **not** delegate duplicate inspection of the same directory or files to subagents.
- Only spawn subagents when **multiple independent large material sources** are mounted, assigning strictly disjoint paths so the main thread and subagents never read the same files twice.

## 3. Clean Output Contract (`host-direct-v1`)

- **Host-direct access**: Mounted server materials are directly readable on the host at `source.absolute_path` under the active `host-direct-v1` capability grant (no OS `chroot` sandbox). Standard first-time initial understanding only reads mounted materials in place and returns a concise structured summary—mounted paths remain persistently readable throughout the Quest after creation is accepted. Native read-only Shell commands (`ls`, `find`, `head`, `sed`, etc.) and file tools are directly usable even though not listed in the MCP catalog, **but initial creation understanding itself does not perform web or external literature search** (external discovery runs in Step 2 DeepFetch, matching the runtime `web_search="disabled"` setting).
- **No unnecessary copying or custody**: Only use `research_workspace.materials.copy` when explicitly needed; if a copy call ends with an unknown outcome, reconcile it with `effects.reconcile` passing `operation_id="research_workspace.materials.copy"` and the exact same `effect_id` instead of blindly retrying. Standard first-time reconnaissance omits `selection`, `read_ranges`, and `witness_ref` (those belong only to `reassessment.additions`).
- **`coverage`**: Emit at most **one entry per mounted `material_key`** using the short alias (`M1`, `M2`, ...) from `mounted_references_summary` (never copy long internal hashes or duplicate a `material_key`), with `{material_key, kind, unread_description}`. A directory is always `partial` or `unread` (never `read`). Note both unread subdirectories/files and unstarted research areas concisely in `unread_description`.
- **`sources`**: Cite only mounted materials using their short `material_key` (`M1`, `M2`, ...) from `mounted_references_summary` paired with a concise `location` such as `README_MATERIALS.md:1-40`. For statements derived only from the user's brief or describing unstarted experiments or gaps, leave `sources: []`—never put `quest_init_...`, draft IDs, or non-material IDs into `sources`.
- **Conciseness & provenance**: Prefer high-signal brevity over exhaustive lists—target **5–8 crisp bullets total across all six buckets combined**, merge overlapping points instead of duplicating across buckets, leave irrelevant or empty buckets `[]`, and set `ref` or `conditions` to `null` when unnecessary (the system assigns unique IDs automatically). Never fabricate Cycle `Run` provenance or experimental metrics for external materials.
- **DeepFetch literature synthesis (`first-question-synthesis`)**: When drafting Question 1 with an accepted literature snapshot, return a **lightweight literature delta** (`search_assessment` plus required `corrections[]`—pass `[]` if none apply, and `[]` is mandatory when `completion == "honest_empty"`; use the short `material_key` aliases `M1`, `M2`, ... from `mounted_references_summary` in `original_sources`, or `[]` if brief-only; each correction requires at least one `literature_sources` entry) rather than rewriting the entire prior `understanding`.

## 4. Explaining Preparation to the Human

- Explain findings and preparation choices in connected, everyday language: what materials and literature support the starting point, what gaps or caveats remain, and why the proposed problem framing fits the user's goal.
- Keep every technical reference, file path, and citation strictly grounded in observed outputs.

## 5. Conditional References (Skip During Standard First-Time Initial Understanding)

- **CONDITIONAL — skip during standard first-time initial understanding**: Read [Creation Context Contract](references/context-contract.md) only for pre-Quest boundary details or when working inside the [Manual Question drafting window](references/context-contract.md#manual-question-drafting-window).
- **CONDITIONAL — skip during standard first-time initial understanding**: Read [Source Evidence](references/source-evidence.md) only when performing a `reassessment` against a prior basis.
- **CONDITIONAL — skip during standard first-time initial understanding**: Read [Literature Corrections](references/literature-corrections.md) only when drafting with an accepted `literature_snapshot` or handling inherited literature during reassessment.
