# Creation Context & Drafting Contracts

This contract defines the inputs, inheritance boundaries, and output expectations for Quest initialization and manual Question drafting under `host-direct-v1`.

## 1. Creation Operation Scope (`host-direct-v1`)

- Creation inspection and material copying operate directly on the host under the active creation operation grant (`host-direct-v1` capability binding—not an OS sandbox or separate "protected environment").
- Pre-Quest initialization has `quest_ref = null`: Quest Research Graph content readers (`research_graph.questions.page`, `research_graph.literature.page`, `research_graph.literature.read`) are statically unavailable. Ground every statement in explicit `creation_basis` witnesses and authorized creation-operation reads.
- Unknown-outcome `research_workspace.materials.copy` calls must be checked via `effects.reconcile` with `operation_id="research_workspace.materials.copy"` and the same `effect_id`.

## 2. First-Question synthesis (single session)

- Run initial context synthesis, literature triage, and Question Proposal preparation in one cohesive session—no legacy parent/child session splitting or forked child synthesis flow.
- Keep provenance clean: external user files and baseline descriptions are starting inputs, never fabricated Cycle `Run` or `Evaluation` records.

## Manual Question drafting window

- In `manual_question_creation` inside an existing Quest, drafting inherits the active Quest context (latest `QuestGoal`, accepted Research Graph state, confirmed Seed, and active manual-window external materials accessible via the delivered host mount paths and `research_workspace.materials.read`).
- The assistant may generate or rewrite a complete six-field `Proposal` (`title`, `unknown_statement`, `answer_shape`, `applicability_scope`, `background_context`, `requirements_constraints`) directly for human review and editing in the drafting form; formal creation happens only when the human confirms submission.
- Keep edits faithful to human-stated constraints and existing verified literature; if the human asks to explore a new tangent, make the scope shift explicit rather than silently rewriting prior accepted conclusions.
