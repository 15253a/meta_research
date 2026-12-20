"""Shared asset-retirement helper for manual/reference creation tests.

Retired selection[] copy-on-creation tests were removed in r9 Ticket #05
because 3-block MaterialUnderstanding leaves original materials read-only
in place instead of auto-creating asset versions during Creation.
"""


def _retire(client, headers, runtime, binding, key):
    from test_public_first_question_deepfetch import _write_headers

    memory = runtime.owners.research_memory
    return client.post(
        f"/api/v1/research-assets/{binding['version_ref']}/retirement",
        headers=_write_headers(headers, key),
        json={
            "expected_revision": memory.query_asset_lifecycle(binding["asset_ref"])["revision"],
            "expected_reference_revision": runtime.owners.research_graph.query_asset_reference_revision(),
            "explanation": "The source has a verified error and no remaining research or explanatory value.",
            "low_value": True,
            "obsolete": True,
            "incorrect": True,
            "impact_understood": True,
            "has_explanation_value": False,
        },
    )
