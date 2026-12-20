# Literature corrections

> **Conditional reference — skip during standard first-time initial understanding and direct routes without literature.** Read only when drafting with an accepted `literature_snapshot` (or inherited literature) or when handling `prior_literature` during reassessment.

## Reading the accepted literature snapshot

- When `context_files` delivers `literature.json`, `papers.json`, and `literature-reader.json`, read `literature.json` and `papers.json` for accepted evidence, coverage, and limits; follow `literature-reader.json` only for the specific summary or full-text sections needed through the granted scoped Reader—do not preload every paper's full text.
- When `inherited-literature.json` is delivered in `context_files` (during post-reassessment synthesis), read it and its scoped Reader on demand; inherited literature retains its original snapshot, run, and basis binding without masquerading as a new search.
- Keep reported paper claims, cross-paper synthesis, and your own inference distinct.

## Three Branches & Output Envelopes

1. **Reassessment (`reassessment` with `prior_literature`)**:
   - **No `inherited-literature.json` file is generated** during reassessment; read `reassessment.prior_literature` directly from the task payload (and use the granted scoped MCP reader if needed).
   - Return one `literature_decisions` entry for each supplied prior snapshot: `{snapshot_ref, disposition ("retain"|"discard"), reason}` (no `snapshot_hash` required).
2. **First-Question Synthesis (`first-question-synthesis`)**:
   - Output envelope is `{"content": <5-field Question>, "revision": <lightweight revision or null>}`.
   - With a new DeepFetch `literature_snapshot`: return a **lightweight `revision` delta** (`search_assessment` and required `corrections[]`)—do **not** rewrite the prepared 3-block understanding.
   - Direct route without a new `literature_snapshot`: return `revision = null` (even when `inherited-literature.json` is present).
3. **Manual Question Creation (`manual_question_creation`)**:
   - With manual-window materials (`inputs` present) and an accepted DeepFetch `literature_snapshot`: output envelope is `{"reply": ..., "proposal": <5-field Question>, "revision": <lightweight revision>}` (using `literature.json`, `papers.json`, `literature-reader.json` in `context_files`).
   - Without manual-window materials (`inputs` absent) and with DeepFetch `literature_snapshot`: the bounded snapshot summary/papers are inlined directly in the prompt; output envelope is `{"reply": ..., "proposal": <5-field Question>}` (no `revision` field).

## Lightweight literature delta (`revision`)

- `search_assessment` (required non-empty string): concisely summarize what the accepted literature search established, what remains open, or state honestly that the search was empty or unchanged without inventing corrections.
- `corrections` (**required array**—pass `[]` if no corrections apply, and `[]` is **mandatory** when `completion == "honest_empty"`): each entry requires:
  - `subject` (non-empty string naming the claim, assumption, or topic being evaluated),
  - `disposition` (`confirmed`, `qualified`, `contradicted`, or `unresolved`),
  - `explanation` (non-empty string),
  - `material_keys` (array of short aliases such as `M1`, `M2` from `mounted_references_summary`; `[]` if brief-only),
  - `citations` (array with **at least 1** `{paper_id, locator}` using clean `paper_id` from the accepted snapshot; `locator` may be `""` when unlocalized).
- Keep prior basis citations intact without re-reading unchanged mounted materials.

## Minimal Valid Lightweight Revision Example

<!-- gate-c: first_creation_revision -->
```json
{
  "search_assessment": "Accepted DeepFetch snapshot identified one peer-reviewed paper qualifying the baseline assumption.",
  "corrections": [
    {
      "subject": "Baseline calibration assumption",
      "disposition": "qualified",
      "explanation": "Paper reports baseline calibration degrades under cold-shift evaluation.",
      "material_keys": [
        "M1"
      ],
      "citations": [
        {
          "paper_id": "doi:10.1000/example.one",
          "locator": "Section 2, Table 1"
        }
      ]
    }
  ]
}
```
