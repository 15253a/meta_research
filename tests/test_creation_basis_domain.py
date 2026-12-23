import pytest

from meta_research.creation_basis import (
    CreationValidationError,
    empty_understanding,
    understanding_schema,
    validate_reference_understanding,
)
from meta_research.creation_inputs import CreationAnchor, CreationInputIdentity, MaterialSet


@pytest.mark.parametrize("field", ["key_findings", "gaps_and_conflicts"])
def test_reference_schema_allows_uncited_brief_statements_and_rejects_forged_sources(field):
    from jsonschema import Draft202012Validator

    value = empty_understanding()
    if field == "key_findings":
        value[field] = [{
            "text": "No experimental work has started yet per the user brief.",
            "kind": "observed",
            "sources": [],
        }]
    else:
        value[field] = [{
            "text": "Ablation baselines are not yet supplied.",
            "sources": [],
        }]
    Draft202012Validator(understanding_schema(references=True)).validate(value)
    Draft202012Validator(understanding_schema(references=True, lightweight=True)).validate(value)
    anchor = CreationAnchor("quest_initialization", "initialization", None, 1, "a" * 64)
    inputs = MaterialSet(anchor, ())
    accepted = validate_reference_understanding(
        value, inputs, CreationInputIdentity(anchor, inputs.set_hash, ()), None
    )
    assert accepted[field][0]["sources"] == []

    # Forged / unrecognized material citations must still be rejected with exact field paths.
    value[field][0]["sources"] = [{"material_key": "material:forged", "location": "notes.md:1"}]
    with pytest.raises(CreationValidationError, match="creation_understanding_invalid") as exc_info:
        validate_reference_understanding(
            value, inputs, CreationInputIdentity(anchor, inputs.set_hash, ()), None
        )
    assert any(f"{field}[0].sources[0]" in err for err in exc_info.value.validation_errors)
