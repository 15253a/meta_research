# Source evidence

> **Conditional reference — skip during standard first-time initial understanding.** Read only when performing a `reassessment` against a prior basis.

## Citations and 3-block understanding

- Registered server references are persistent read-only entrances directly accessible on the host at `source.absolute_path`.
- Both initial reconnaissance and reassessment use the same 3-block `MaterialUnderstanding` schema:
  - `materials[]`: `{material_key, summary, read_status ("read"|"partial"|"unread"), unread_scope}` (using short aliases `M1`, `M2`, ...).
  - `key_findings[]` (may be `[]`): `{text, kind ("observed"|"inferred"), sources: [{material_key, location}]}` with relaxed natural `location`.
  - `gaps_and_conflicts[]` (may be `[]`): `{text, sources: [{material_key, location}]}`.
- Never invent unregistered IDs or pass 64-hex hashes (`basis_hash`, `snapshot_hash`, or any expected hash parameter).

## Diff-less reassessment

- Applies only when `reassessment` is supplied in the task payload. Read only the changed or affected materials.
- Return `{change_summary, understanding, literature_decisions[]}` — there is **no** statement-level diff (`predecessor`, `decisions`, `additions`, `inherited_evidence`, `inherited_selection_keys`, `prior_statement_ref`, `replacement_refs`, `basis_hash`, or `snapshot_hash`).
- The system binds the predecessor internally behind the gate.
- In `literature_decisions[]`, emit one `{snapshot_ref, disposition ("retain"|"discard"), reason}` per snapshot in `prior_literature`. Retained snapshots preserve their original binding automatically.

## Minimal Valid Reassessment Example

<!-- gate-c: first_creation_reassessment -->
```json
{
  "change_summary": "Updated calibration script changed threshold assumptions; README remains valid.",
  "understanding": {
    "materials": [
      {
        "material_key": "M1",
        "summary": "README and updated calibrate.py describing room-temperature runs.",
        "read_status": "partial",
        "unread_scope": "Remaining data files stay unread until Cycle 1."
      }
    ],
    "key_findings": [
      {
        "text": "Updated calibration threshold is 0.92 under room-temperature runs.",
        "kind": "observed",
        "sources": [
          {
            "material_key": "M1",
            "location": "calibrate.py:1-15"
          }
        ]
      }
    ],
    "gaps_and_conflicts": []
  },
  "literature_decisions": []
}
```
