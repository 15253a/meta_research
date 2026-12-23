from meta_research.research_content import research_content_operations
from meta_research.semantic_mcp import SemanticMcpGateway
from meta_research.semantic_owner_gateway import effects_reconcile_operation
from test_dataset_effect_scope_recovery import _scope
from test_public_research_asset_web import _authenticated_client
from test_research_datasets import _runtime, _quest


def channel(runtime, question, generation=1):
    scope = _scope(
        runtime,
        quest_ref=question.quest_ref,
        run_ref=f"asset-lc-{question.quest_ref}"[:64],
        root_ref=f"asset-root-{question.quest_ref}"[:64],
        generation=generation,
        root_kind="idea",
    )
    operations = (
        *research_content_operations(
            research_graph=runtime.owners.research_graph,
            research_memory=runtime.owners.research_memory,
            agent_runtime=runtime.owners.agent_runtime,
        ),
        effects_reconcile_operation(
            agent_runtime=runtime.owners.agent_runtime,
            research_graph=runtime.owners.research_graph,
            research_memory=runtime.owners.research_memory,
        ),
    )
    gateway = SemanticMcpGateway(operations)
    token, _ = gateway.issue_channel(
        run_ref=scope["run_ref"],
        attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"],
        fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"],
        root_kind="idea",
        phase="primary",
        operation_ids=tuple(op.semantic_operation_id for op in operations),
    )

    def call(name, **arguments):
        _, response = gateway.dispatch(
            token.token,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/list" if name is None else "tools/call",
                "params": {} if name is None else {"name": name, "arguments": arguments},
            },
        )
        return response["result"]

    return call


def test_scoped_intake_retry_waits_for_a_current_caller_after_storage_failure(
    tmp_path, monkeypatch
):
    from sqlalchemy import text
    from meta_research.owners.common import OwnerConflict
    import meta_research.owners.research_memory as memory_module

    runtime = _runtime(tmp_path / "scoped-retry")
    try:
        question = _quest(runtime, "retry")
        call = channel(runtime, question)
        memory = runtime.owners.research_memory
        original = memory._accept_prepared_asset

        def fail_once(*args, **values):
            monkeypatch.setattr(memory, "_accept_prepared_asset", original)
            raise OwnerConflict("asset_source_unavailable")

        monkeypatch.setattr(memory_module, "ASSET_INTAKE_RETRY_BASE_SECONDS", 0)
        monkeypatch.setattr(memory, "_accept_prepared_asset", fail_once)
        arguments = dict(
            effect_id="recoverable",
            intake={
                "source_kind": "text",
                "custody_mode": "managed",
                "display_name": "recoverable.txt",
                "text": "Exact retry content.\n",
            },
        )
        before = [
            memory.query_asset_version(item.memory_ref)
            for item in memory.query_asset_inventory()
        ]
        result = call("research_memory.assets.intake", **arguments)
        assert not result["isError"], result
        assert result["structuredContent"]["status"] == "queued"
        job_ref = result["structuredContent"]["job_ref"]
        next_call = channel(runtime, question, generation=2)
        assert call("research_memory.assets.intake", **arguments)["isError"]
        assert memory.process_asset_intake_once() is False
        assert memory.query_asset_intake(job_ref).status == "queued"
        assert memory.query_asset_intake(job_ref).asset is None
        after = [
            memory.query_asset_version(item.memory_ref)
            for item in memory.query_asset_inventory()
        ]
        assert after == before
        accepted = next_call("research_memory.assets.intake", **arguments)
        assert not accepted["isError"], accepted
        assert accepted["structuredContent"]["status"] == "accepted"
        version_ref = accepted["structuredContent"]["asset"]["version_ref"]
        assert (
            memory.materialize_asset(version_ref).content == b"Exact retry content.\n"
        )
    finally:
        runtime.close()


def test_http_and_semantic_share_exact_correction_and_retirement_contract(tmp_path):
    runtime = _runtime(tmp_path / "adapters")
    client, headers = _authenticated_client(runtime)
    try:
        one = _quest(runtime, "one")
        call = channel(runtime, one)
        two = _quest(runtime, "two")
        call_two = channel(runtime, two)

        def semantic_intake(key, body, **values):
            result = call(
                "research_memory.assets.intake",
                effect_id=key,
                intake={
                    "source_kind": "text",
                    "custody_mode": "managed",
                    "display_name": key + ".txt",
                    "media_type": "text/plain",
                    "text": body,
                    **values,
                },
            )
            assert result["isError"] is False, result
            assert result["structuredContent"]["status"] == "accepted"
            return result["structuredContent"]["asset"]

        with client:
            first = semantic_intake("original", "wrong unit\n")
            basis = semantic_intake("basis", "calibrated unit\n")
            state = call(
                "research_memory.assets.lifecycle", version_ref=first["version_ref"]
            )["structuredContent"]
            assert state["revision"] == 1
            basis_binding = runtime.owners.research_memory.query_asset_version(
                basis["version_ref"]
            ).as_binding().as_dict()
            correction = {
                "kind": "correction",
                "predecessor_version_ref": first["version_ref"],
                "expected_revision": 1,
                "explanation": "Corrects only the transcription; comparison needs recheck.",
                "error": "Wrong unit",
                "scope": "Instrument transcription",
                "evidence_bindings": [basis_binding],
                "impact": [
                    {
                        "work_ref": "comparison",
                        "judgment": "recheck",
                        "explanation": "Recompute using calibrated units.",
                    }
                ],
            }
            response = client.post(
                "/api/v1/research-assets/intakes",
                headers={**headers, "Idempotency-Key": "http-correction"},
                json={
                    "source_kind": "text",
                    "custody_mode": "managed",
                    "display_name": "corrected.txt",
                    "media_type": "text/plain",
                    "text": "right unit\n",
                    "asset_ref": first["asset_ref"],
                    "change": correction,
                },
            )
            assert response.status_code == 201, response.text
            second = response.json()["asset"]
            lifecycle = call(
                "research_memory.assets.lifecycle", version_ref=first["version_ref"]
            )["structuredContent"]
            assert lifecycle["current_version_ref"] == second["version_ref"]
            detail = client.get(
                "/api/v1/research-assets/" + first["version_ref"]
            ).json()
            from meta_research.asset_lifecycle_operations import _public_lifecycle_changes
            assert _public_lifecycle_changes(detail["lifecycle"]["changes"]) == lifecycle["changes"]
            for asset, literal in ((first, "wrong unit\n"), (second, "right unit\n")):
                page = call(
                    "research_memory.content.read",
                    source_ref=asset["version_ref"],
                    version_ref=asset["version_ref"],
                )
                assert page["isError"] is False, page
                assert page["structuredContent"]["text"] == literal
                assert (
                    client.get(
                        "/api/v1/research-assets/" + asset["version_ref"] + "/content"
                    ).content
                    == literal.encode()
                )
            assert (
                call_two(
                    "research_memory.assets.lifecycle", version_ref=first["version_ref"]
                )["structuredContent"]["code"]
                == "asset_quest_scope_invalid"
            )
            disposable = semantic_intake("disposable", "obsolete incorrect draft\n")
            state = call(
                "research_memory.assets.lifecycle",
                version_ref=disposable["version_ref"],
            )["structuredContent"]
            retire_body = {
                "expected_revision": 1,
                "expected_reference_revision": state["reference_revision"],
                "explanation": "Verified obsolete draft with no dependent research or explanation value.",
                "low_value": True,
                "obsolete": True,
                "incorrect": True,
                "impact_understood": True,
                "has_explanation_value": False,
            }
            retired_resp = client.post(
                f"/api/v1/research-assets/{disposable['version_ref']}/retirement",
                headers={**headers, "Idempotency-Key": "retire-draft"},
                json=retire_body,
            )
            assert retired_resp.status_code == 201, retired_resp.text
            fact = retired_resp.json()
            assert fact["kind"] == "retirement"
            assert (
                client.get(
                    "/api/v1/research-assets/" + disposable["version_ref"]
                ).json()["lifecycle"]["changes"][-1]
                == fact
            )
            assert (
                runtime.owners.research_memory.query_current_asset(
                    disposable["asset_ref"]
                )
                is None
            )
            retired_page = call("research_memory.assets.page")["structuredContent"]
            retired_item = next(
                item for item in retired_page["items"]
                if item["asset"]["asset_ref"] == disposable["asset_ref"]
            )
            assert retired_item["asset"]["version_ref"] == disposable["version_ref"]
            assert retired_item["asset"]["lifecycle_state"] == "retired"
            assert retired_item["lifecycle"]["current_version_ref"] is None
            assert retired_item["lifecycle"]["state"] == "retired"
            retired_detail = call(
                "research_memory.assets.lifecycle",
                version_ref=disposable["version_ref"],
            )["structuredContent"]
            assert retired_detail["versions"][0]["state"] == "retired"
            assert retired_detail["changes"][-1] == _public_lifecycle_changes([fact])[0]
            assert (
                call(
                    "research_memory.content.read",
                    source_ref=disposable["version_ref"],
                    version_ref=disposable["version_ref"],
                )["structuredContent"]["text"]
                == "obsolete incorrect draft\n"
            )
            protected = client.post(
                f"/api/v1/research-assets/{basis['version_ref']}/retirement",
                headers={**headers, "Idempotency-Key": "retire-basis"},
                json=retire_body,
            )
            assert protected.status_code == 409, protected.text
            assert protected.json()["detail"]["code"] == "asset_retirement_blocked"
            assert protected.json()["detail"]["details"]["reasons"] == [
                "active_references"
            ]
            channel(runtime, one, generation=2)
            assert (
                call(
                    "research_memory.assets.intake",
                    effect_id="stale-after-rotate",
                    intake={
                        "source_kind": "text",
                        "custody_mode": "managed",
                        "display_name": "stale.txt",
                        "text": "stale\n",
                    },
                )["isError"]
                is True
            )
    finally:
        runtime.close()


def test_http_and_semantic_require_and_preserve_a_no_affected_work_assessment(tmp_path):
    runtime = _runtime(tmp_path / "no-work-assessment")
    client, headers = _authenticated_client(runtime)
    try:
        question = _quest(runtime, "no-work")
        call = channel(runtime, question)
        discovered = next(
            tool for tool in call(None)["tools"]
            if tool["name"] == "research_memory.assets.intake"
        )
        change_schema = discovered["inputSchema"]["properties"]["intake"]["properties"]["change"]
        assert "no_affected_work_explanation" in change_schema["properties"]
        assert "Required for correction when impact is omitted or empty" in change_schema["properties"]["no_affected_work_explanation"]["description"]

        def intake(key, literal, **values):
            result = call(
                "research_memory.assets.intake", effect_id=key,
                intake={
                    "source_kind": "text", "custody_mode": "managed",
                    "display_name": key + ".txt", "text": literal, **values,
                },
            )
            assert not result["isError"], result
            assert result["structuredContent"]["status"] == "accepted"
            return result["structuredContent"]["asset"]

        first = intake("unused-draft", "unused draft: 1000 g\n")
        basis = intake("calibration", "instrument sheet: 1000 mg\n")
        basis_binding = runtime.owners.research_memory.query_asset_version(
            basis["version_ref"]
        ).as_binding().as_dict()
        change = {
            "kind": "correction", "predecessor_version_ref": first["version_ref"],
            "expected_revision": 1, "explanation": "Corrects the unused draft unit.",
            "error": "Milligrams were transcribed as grams.", "scope": "Unused draft.",
            "evidence_bindings": [basis_binding],
            "impact": [],
        }
        semantic_change = {
            "kind": "correction", "predecessor_version_ref": first["version_ref"],
            "expected_revision": 1, "explanation": "Corrects the unused draft unit.",
            "error": "Milligrams were transcribed as grams.", "scope": "Unused draft.",
            "evidence_version_refs": [basis["version_ref"]],
            "impact": [],
        }
        body = {
            "source_kind": "text", "custody_mode": "managed",
            "display_name": "checked-draft.txt", "text": "unused draft: 1000 mg\n",
            "asset_ref": first["asset_ref"], "change": change,
        }
        with client:
            denied = client.post(
                "/api/v1/research-assets/intakes", json=body,
                headers={**headers, "Idempotency-Key": "no-assessment"},
            )
            assert denied.status_code == 422, denied.text
            assert (
                denied.json()["detail"]["code"]
                == "asset_change_no_affected_work_explanation_required"
            )
            denied = call(
                "research_memory.assets.intake",
                effect_id="no-assessment",
                intake={**body, "change": semantic_change},
            )
            assert denied["isError"]
            assert denied["structuredContent"]["code"] == "semantic_input_schema_mismatch"
            assessment = "Checked the Quest inventory and this unused draft; no accepted work uses this observation."
            change["no_affected_work_explanation"] = assessment
            accepted = client.post(
                "/api/v1/research-assets/intakes", json=body,
                headers={**headers, "Idempotency-Key": "checked-assessment"},
            )
            assert accepted.status_code == 201, accepted.text
            second = accepted.json()["asset"]
            assert client.post(
                "/api/v1/research-assets/intakes", json=body,
                headers={**headers, "Idempotency-Key": "checked-assessment"},
            ).json()["asset"] == second
            detail = client.get("/api/v1/research-assets/" + first["version_ref"]).json()
            fact = detail["lifecycle"]["changes"][-1]
            assert fact["impact"] == []
            assert fact["no_affected_work_explanation"] == assessment
            semantic_change = {key: value for key, value in semantic_change.items() if key != "impact"}
            semantic_change.update(
                predecessor_version_ref=second["version_ref"],
                expected_revision=2,
                no_affected_work_explanation=assessment,
            )
            arguments = {
                "effect_id": "semantic-checked-assessment",
                "intake": {**body, "text": "unused draft: 1 g\n", "change": semantic_change},
            }
            third = call("research_memory.assets.intake", **arguments)
            assert not third["isError"], third
            assert third["structuredContent"]["status"] == "accepted"
            assert (
                call("research_memory.assets.intake", **arguments)["structuredContent"]
                == third["structuredContent"]
            )
            assert (
                call(
                    "effects.reconcile",
                    operation_id="research_memory.assets.intake",
                    effect_id=arguments["effect_id"],
                )["structuredContent"]
                == {"status": "accepted", "result": third["structuredContent"]}
            )
            lifecycle = call(
                "research_memory.assets.lifecycle", version_ref=first["version_ref"]
            )["structuredContent"]
            assert lifecycle["changes"][-1]["no_affected_work_explanation"] == assessment
            assert lifecycle["changes"][-1]["impact"] == []
            assert (
                client.get("/api/v1/research-assets/" + first["version_ref"] + "/content").content
                == b"unused draft: 1000 g\n"
            )
    finally:
        runtime.close()


def test_semantic_asset_discovery_uses_one_filtered_page(tmp_path):
    runtime = _runtime(tmp_path / "pages")
    try:
        question = _quest(runtime, "page")
        call = channel(runtime, question)
        assets = []
        for index in range(3):
            result = call(
                "research_memory.assets.intake",
                effect_id=f"page-{index}",
                intake={
                    "source_kind": "text",
                    "custody_mode": "managed",
                    "display_name": f"match-{index}.txt",
                    "text": f"literal {index}",
                },
            )
            assert result["isError"] is False, result
            assets.append(result["structuredContent"]["asset"])
        runtime.owners.research_graph.accept_asset_role(
            binding=runtime.owners.research_memory.query_asset_version(
                assets[0]["version_ref"]
            ).as_binding(),
            role="evidence",
            quest_ref=question.quest_ref,
            idempotency_key="also-a-role",
        )
        refs, offset = [], 0
        while True:
            result = call(
                "research_memory.assets.page", query="match", offset=offset, limit=1
            )["structuredContent"]
            assert len(result["items"]) == 1
            assert result["items"][0]["asset"]["lifecycle_state"] == "current"
            refs.append(result["items"][0]["asset"]["asset_ref"])
            if result["next_offset"] is None:
                break
            offset = result["next_offset"]
        assert refs == sorted(asset["asset_ref"] for asset in assets)
    finally:
        runtime.close()


def test_legacy_asset_page_labels_unselected_without_inferring_current(tmp_path):
    import sqlite3
    from meta_research.owners.research_memory import AssetIntakeRequest

    path = tmp_path / "legacy-page"
    runtime = _runtime(path)
    question = _quest(runtime, "legacy-page")
    asset = runtime.owners.research_memory.submit_asset_intake(
        AssetIntakeRequest(
            source_kind="text", custody_mode="managed",
            display_name="legacy-page.txt", content=b"legacy exact\n",
        ),
        idempotency_key="legacy-page",
    ).asset
    assert asset is not None
    runtime.owners.research_graph.accept_asset_role(
        binding=asset.as_binding(), role="evidence", quest_ref=question.quest_ref,
        idempotency_key="legacy-page-role",
    )
    database = runtime.data_root.database
    runtime.close()
    from alembic import command
    from alembic.config import Config
    from importlib.resources import files
    from sqlalchemy import URL, create_engine, event
    from meta_research.migration import _begin_migration_transaction, _configure_migration_sqlite

    with sqlite3.connect(database) as connection:
        head_rev = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        connection.execute("DROP TABLE rm_asset_changes")
        connection.execute("DROP TABLE rm_asset_version_lifecycle")
        connection.execute("DROP TABLE rm_asset_lifecycle")
        connection.execute(
            "UPDATE alembic_version SET version_num='0059_research_environments'"
        )
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(database)), future=True)
    event.listen(engine, "connect", _configure_migration_sqlite)
    event.listen(engine, "begin", _begin_migration_transaction)
    config = Config()
    config.set_main_option("script_location", str(files("meta_research.migrations")))
    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0060_asset_lifecycle")
    finally:
        engine.dispose()
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE alembic_version SET version_num = ?", (head_rev,))
    migrated = _runtime(path)
    try:
        call = channel(migrated, question, generation=2)
        item = call("research_memory.assets.page", query="legacy-page")[
            "structuredContent"
        ]["items"][0]
        assert item["asset"]["version_ref"] == asset.version_ref
        assert "receipt" not in item["asset"]
        assert (
            migrated.owners.research_memory.query_asset_version(asset.version_ref).as_public_dict()["receipt"]
            == asset.as_public_dict()["receipt"]
        )
        assert item["asset"]["lifecycle_state"] == "unselected"
        assert item["lifecycle"]["current_version_ref"] is None
        assert item["lifecycle"]["state"] == "unselected"
        lifecycle_detail = call("research_memory.assets.lifecycle", version_ref=asset.version_ref)["structuredContent"]
        assert lifecycle_detail["versions"][0]["state"] == "unselected"
        assert (
            call(
                "research_memory.content.read", source_ref=asset.version_ref,
                version_ref=asset.version_ref,
            )["structuredContent"]["text"] == "legacy exact\n"
        )
    finally:
        migrated.close()


def test_current_full_conformance_accepts_the_expanded_asset_operation_catalog(
    tmp_path,
):
    from test_harness_full_conformance import _runtime, _full_request
    from meta_research.harness import FULL_CONFORMANCE_V2

    runtime, _ = _runtime(tmp_path / "asset-catalog-conformance")
    try:
        admitted = runtime.harnesses.start_full_conformance(_full_request())
        assert admitted.contract_ref == FULL_CONFORMANCE_V2
        required = {
            binding["semantic_operation_id"]
            for binding in admitted.runs[0].mcp_binding.operation_bindings
        }
        assert {
            "research_memory.assets.page",
            "research_memory.assets.lifecycle",
            "research_memory.assets.intake",
            "effects.reconcile",
        } <= required
        for _ in range(4):
            if runtime.harnesses.query_status()["status"] == "ready":
                break
            assert runtime.harnesses.advance_full_conformance(
                mcp_base_url="http://127.0.0.1:8765"
            )
        assert runtime.harnesses.query_status()["status"] == "ready"
    finally:
        runtime.close()
