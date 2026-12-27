import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from tests.conftest import submit_run
from worthpilot import agent
from worthpilot.adapters import SourceError
from worthpilot.agent import AgentAction, ShoppingAgent, request_action
from worthpilot.config import Settings
from worthpilot.pipeline import execute_run


def action(kind, **updates):
    return AgentAction(
        action=kind,
        query=updates.get("query"),
        item_ids=updates.get("item_ids", []),
        recommended_ids=updates.get("recommended_ids", []),
        evidence_ids=updates.get("evidence_ids", []),
        rationale="Offline test action",
    )


def live_settings(settings):
    return settings.model_copy(
        update={
            "model_mode": "live",
            "model_name": "offline-test-model",
            "allow_model_calls": True,
            "openai_api_key": SecretStr("offline-not-a-real-key"),
        }
    )


async def test_observe_act_review_graph_offline(
    repository, settings, shopping_request, monkeypatch
):
    settings = live_settings(settings)
    observations = []

    async def decide(_settings, observation):
        observations.append(observation)
        if observation["turn"] == 1:
            result = action("search", query="laptop 16GB RAM 512GB SSD")
        elif observation["turn"] == 2:
            identifiers = [row["id"] for row in observation["search_results"]][:4]
            result = action("details", item_ids=identifiers)
        else:
            passed = [row for row in observation["comparisons"] if row["status"] == "passed"][:3]
            result = action(
                "finish",
                recommended_ids=[row["candidate"]["candidate_id"] for row in passed],
                evidence_ids=[row["evidence_ids"][0] for row in passed],
            )
        return result, {"duration_ms": 1, "total_tokens": 20, "cost": None}

    monkeypatch.setattr(agent, "request_action", decide)
    created = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    run = repository.run(created["id"])
    assert run["status"] in {"succeeded", "partial"}, run["error"]
    assert run["model_calls"] == 3 and run["tool_calls"] == 5
    assert len(run["report"]["comparisons"]) == 4
    assert run["report"]["recommended_ids"]
    assert observations[2]["comparisons"][0]["evidence_ids"]
    assert sum(event["kind"] == "model_usage" for event in repository.events(run["id"])) == 3


@pytest.mark.parametrize(
    "proposed,state",
    [
        (action("details", item_ids=["invented"]), {"item_ids": ["allowed"]}),
        (
            action("details", item_ids=["allowed"]),
            {"item_ids": ["allowed"], "inspected_ids": ["allowed"]},
        ),
        (action("finish", recommended_ids=["invented"]), {"search_count": 1}),
        (action("finish"), {"search_count": 1, "item_ids": ["uninspected"]}),
        (action("search", query="laptop"), {"search_count": 2}),
        (action("search", query="laptop", item_ids=["extra"]), {}),
    ],
)
def test_invalid_actions_rejected(proposed, state):
    with pytest.raises(SourceError):
        ShoppingAgent(None).validate(proposed, state)


async def test_no_automatic_model_retry_or_fake_report(
    repository, settings, shopping_request, monkeypatch
):
    settings = live_settings(settings)

    async def fail(*_arguments):
        raise SourceError("model_failed", "网关拒绝；无回退")

    monkeypatch.setattr(agent, "request_action", fail)
    created = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    run = repository.run(created["id"])
    assert run["status"] == "failed" and run["model_calls"] == 1
    assert run["report"] is None and not repository.evidence(run["id"])


async def test_model_budget_stops_loop(repository, settings, shopping_request, monkeypatch):
    settings = live_settings(settings).model_copy(update={"max_model_calls": 1})

    async def decide(*_arguments):
        return action("search", query="laptop"), {"duration_ms": 1}

    monkeypatch.setattr(agent, "request_action", decide)
    created = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    run = repository.run(created["id"])
    assert run["error"]["code"] == "budget_exhausted"
    assert run["model_calls"] == 1 and run["tool_calls"] == 1 and run["report"] is None


async def test_cancel_during_model_call_cannot_execute_tool(
    repository,
    settings,
    shopping_request,
    monkeypatch,
):
    entered, released = asyncio.Event(), asyncio.Event()
    settings = live_settings(settings)

    async def decide(*_arguments):
        entered.set()
        await released.wait()
        return action("search", query="laptop"), {"duration_ms": 1}

    monkeypatch.setattr(agent, "request_action", decide)
    created = submit_run(repository, settings, shopping_request)
    running = asyncio.create_task(execute_run(repository, settings, repository.claim()))
    await asyncio.wait_for(entered.wait(), timeout=5)
    repository.cancel(created["id"])
    released.set()
    await asyncio.wait_for(running, timeout=5)
    run = repository.run(created["id"])
    assert run["status"] == "cancelled" and run["model_calls"] == 1 and run["tool_calls"] == 0


async def test_shop_agent_and_retention_offline(
    repository,
    settings,
    shopping_request,
    monkeypatch,
):
    from datetime import timedelta

    from sqlalchemy import update

    from tests.test_shop import PRODUCT_ID, product
    from worthpilot.domain import utcnow
    from worthpilot.persistence import NotFound, Run
    from worthpilot.retention import purge_shop_snapshots
    from worthpilot.shop import ShopAdapter

    settings = live_settings(settings).model_copy(
        update={
            "data_mode": "live",
            "live_source": "shop",
            "allow_shop_calls": True,
        }
    )
    request = shopping_request.model_copy(update={"market": "SHOP_US"})

    async def catalog(_adapter, name, _catalog):
        return {"products": [product()]} if name == "search_catalog" else {"product": product()}

    async def decide(_settings, observation):
        if observation["turn"] == 1:
            result = action("search", query="laptop")
        elif observation["turn"] == 2:
            result = action("details", item_ids=[PRODUCT_ID])
        else:
            comparison = observation["comparisons"][0]
            assert comparison["status"] == "passed"
            result = action(
                "finish",
                recommended_ids=[comparison["candidate"]["candidate_id"]],
                evidence_ids=comparison["evidence_ids"],
            )
        return result, {"duration_ms": 1}

    monkeypatch.setattr(ShopAdapter, "call", catalog)
    monkeypatch.setattr(agent, "request_action", decide)
    created = submit_run(repository, settings, request)
    await execute_run(repository, settings, repository.claim())
    run = repository.run(created["id"])
    assert run["status"] == "succeeded", run["error"]
    facts = repository.evidence(run["id"])
    assert facts[0]["source_kind"] == "shop_public_catalog"
    assert facts[0]["facts"]["offer"]["shipping"] is None
    purge_shop_snapshots(repository, settings)
    assert repository.run(run["id"])["report"]
    with repository.transaction() as database:
        database.execute(
            update(Run)
            .where(Run.id == run["id"])
            .values(
                updated_at=(utcnow() - timedelta(hours=25)).isoformat(),
            )
        )
    purge_shop_snapshots(repository, settings)
    with pytest.raises(NotFound):
        repository.run(run["id"])


def test_explicit_config_reads_reference_not_secret_file(tmp_path, monkeypatch):
    filename = tmp_path / "config.toml"
    filename.write_text(
        'model="deployment"\nmodel_provider="chosen"\n'
        '[model_providers.chosen]\nwire_api="responses"\n'
        'base_url="https://gateway.example/v1"\nenv_key="TEST_GATEWAY_TOKEN"\n'
    )
    monkeypatch.setenv("TEST_GATEWAY_TOKEN", "not-a-real-secret")
    settings = Settings(
        _env_file=None, codex_config=filename, model_mode="live", allow_model_calls=True
    )
    assert settings.model_connection() == (
        "deployment",
        "https://gateway.example/v1",
        "not-a-real-secret",
    )
    assert "not-a-real-secret" not in json.dumps(settings.public())
    monkeypatch.delenv("TEST_GATEWAY_TOKEN")
    assert settings.blockers()


async def test_responses_stream_contract_no_native_tool_roundtrip(settings, monkeypatch):
    settings = live_settings(settings)
    expected = action("search", query="laptop")
    requests = []
    original_client = httpx.AsyncClient

    def reply(request):
        requests.append(request)
        body = json.loads(request.content)
        assert request.url.path == "/v1/responses"
        assert body["store"] is False and body["max_output_tokens"] == 1024
        assert body["text"]["format"]["strict"] is True
        assert "tools" not in body and "previous_response_id" not in body
        output = [
            {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {"type": "output_text", "annotations": [], "text": expected.model_dump_json()}
                ],
            }
        ]
        response = {
            "id": "resp_test",
            "object": "response",
            "created_at": 1,
            "status": "completed",
            "model": "offline-test-model",
            "output": output,
            "usage": {"input_tokens": 100, "output_tokens": 25, "total_tokens": 125},
        }
        event = {"type": "response.completed", "sequence_number": 1, "response": response}
        created = {
            "type": "response.created",
            "sequence_number": 0,
            "response": {**response, "status": "in_progress", "output": []},
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="event: response.created\ndata: "
            + json.dumps(created)
            + "\n\n"
            + "event: response.completed\ndata: "
            + json.dumps(event)
            + "\n\n",
        )

    class OfflineClient(original_client):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, transport=httpx.MockTransport(reply))

    monkeypatch.setattr(httpx, "AsyncClient", OfflineClient)
    result, receipt = await request_action(settings, {"request": {"purpose": "untrusted"}})
    assert result == expected and receipt["total_tokens"] == 125 and receipt["cost"] is None
    assert len(requests) == 1
