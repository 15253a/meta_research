"""Provider generation bounds mirror the exact frozen reference contract."""
from copy import deepcopy
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator

from meta_research.idea_skill import _compile_codex_output_schema
from meta_research.owners.common import canonical_hash
from meta_research.reasoning_contract import ReasoningContractError, validate_scientific_outcome
from meta_research.reasoning_skill import _scientific_outcome_schema, _validate_request
from test_reasoning_skill_adapter import _request, _stage_output


FIELDS = (
    "target_commit_refs",
    "changed_axis_fact_refs",
    "held_fixed_fact_refs",
    "provenance_refs",
    "prior_current_question_outcomes",
)


def _schema_for_refs(field, refs):
    request = _request()
    context = deepcopy(request.context_pack)
    research = context["research_context"]
    if field == "prior_current_question_outcomes":
        research["graph_binding"]["prior_current_question_outcomes"] = [
            {
                "cycle_ref": f"cycle:prior:{index}",
                "request_ref": f"request:prior:{index}",
                "outcome_ref": ref,
                "disposition": "uncertain",
                "outcome_receipt_ref": f"receipt:prior:{index}",
            }
            for index, ref in enumerate(refs)
        ]
    else:
        research["causal_context"][field] = refs
    request = replace(request, context_pack=context, context_pack_hash=canonical_hash(context))
    _validate_request(request)
    return request, _compile_codex_output_schema(_scientific_outcome_schema(request))


def test_compiled_scientific_outcome_schema_stays_fixed_size_across_closure_sizes():
    _req_small, small = _schema_for_refs("target_commit_refs", ["tc-1"])
    _req_large, large = _schema_for_refs("target_commit_refs", sorted(f"tc-{i}" for i in range(100)))
    assert small == large
    causal_branch = small["properties"]["causal_interpretation"]["anyOf"][0]
    assert "attribution_basis_refs" in causal_branch["properties"]
    current_q = small["properties"]["research_synthesis"]["properties"]["current_question"]
    assert "prior_accepted_outcome_refs" not in current_q["properties"]


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("length", [0, 1, 38_000])
def test_compiled_frozen_ref_bound_preserves_empty_and_long_legal_sources(field, length):
    refs = [] if length == 0 else ["r" * length]
    _request_obj, schema = _schema_for_refs(field, refs)
    Draft202012Validator.check_schema(schema)
    causal_branch = schema["properties"]["causal_interpretation"]["anyOf"][0]
    attr_schema = causal_branch["properties"]["attribution_basis_refs"]
    assert Draft202012Validator(attr_schema).is_valid(refs)
    outcome = _stage_output()["scientific_outcome"]
    if length > 0 and field != "prior_current_question_outcomes":
        forged = deepcopy(outcome)
        forged["causal_interpretation"] = {
            "statement": "test causal",
            "attribution_basis_refs": [refs[0] * 2],
            "confounders": ["none"],
        }
        with pytest.raises(ReasoningContractError, match="scientific_outcome_causal_interpretation_invalid"):
            validate_scientific_outcome(
                forged,
                frozen_evidence_closure=list(_request_obj.frozen_evidence_closure),
                frozen_research_context=_request_obj.context_pack["research_context"],
            )
