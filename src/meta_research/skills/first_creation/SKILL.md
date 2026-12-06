---
name: first-creation
description: First Creation guides initial Quest creation and manual Question drafting under host-direct-v1.
---

# Understand existing work

First Creation guides initial Quest creation (from user inputs, literature, and local/server materials) and manual Question drafting inside an existing Quest.

## 1. Host-Direct Creation Boundary (`host-direct-v1`)

- All inspection, copying, and synthesis run directly on the host within granted `host-direct-v1` capabilities (a standard creation operation—no OS `chroot` sandbox and no separate "protected operation" mechanism).
- Read [Creation Context Contract](references/context-contract.md) for window contracts and inheritance rules (including [Manual Question drafting window](references/context-contract.md#manual-question-drafting-window)).
- Follow [Source Evidence](references/source-evidence.md) for strict citation and server material handling, and [Literature Corrections](references/literature-corrections.md) for preserving sealed basis citations vs live reads.

## 2. Single-Session Synthesis & Materials Handling

- Complete literature preparation (via `deepfetch_v4` when invoked), material inspection, and problem formulation directly in this single session—never split into legacy parent/child or forked synthesis trees.
- Use `research_workspace.materials.copy` strictly within the creation operation's granted `reference_ref`, `path`, `observation_ref`, and `effect_id` contract. If any copy call terminates with an unknown outcome, reconcile it with `effects.reconcile` passing `operation_id="research_workspace.materials.copy"` and the exact same `effect_id` instead of blindly retrying.
- After Quest creation is accepted, Quest-level read access to active human-provided files and directories transitions to Quest-level human-interaction material reading (`entry_kind="materials"`, subject to `visible_to_agents`), alongside DeepFetch's scoped access.

## 3. Explaining Preparation to the Human

- Explain findings and preparation choices in connected, everyday language: what materials and literature support the starting point, what gaps or caveats remain, and why the proposed problem framing fits the user's goal.
- Keep every technical reference, file path, and witness citation strictly grounded in observed tool outputs; never invent Run provenance or fabricated experimental metrics for external materials.
