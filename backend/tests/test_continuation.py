import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import update

from tests.conftest import submit_run
from worthpilot import dag_agent
from worthpilot.adapters import DemoAdapter, SourceError
from worthpilot.api import create_app
from worthpilot.dag_agent import PlanProposal, ReviewDecision, template_plan
from worthpilot.domain import Evidence
from worthpilot.evidence_store import AnswerAudit
from worthpilot.persistence import Conflict, Run, Stopped, timestamp
from worthpilot.pipeline import Pipeline, execute_run
from worthpilot.verification import compare


class WorkerDeath(BaseException):
    pass


@pytest.fixture
def dag_settings(settings):
    return settings.model_copy(update={"agent_engine": "dag"})


def live_settings(settings):
    return settings.model_copy(
        update={
            "model_mode": "live",
            "allow_model_calls": True,
            "model_name": "offline-dag-model",
            "openai_api_key": SecretStr("offline-key"),
        }
    )


def mock_clarify_then_finish(monkeypatch, repository, request, run_id):
    calls = []
    seen = {"reviews": 0, "feedback": []}

    async def respond(_settings, schema, _prompt, observation):
        calls.append(schema.__name__)
        if schema is PlanProposal:
            result = PlanProposal.model_validate(template_plan("laptop").model_dump())
        elif schema is ReviewDecision:
            seen["reviews"] += 1
            seen["feedback"].append(observation.get("feedback", ""))
            comparisons = [
                compare(request, Evidence.model_validate(row))
                for row in repository.evidence(run_id)
            ]
            chosen = [row for row in comparisons if row.status == "passed"][:3]
            if not observation.get("feedback"):
                result = ReviewDecision(
                    decision="clarify",
                    reason="need the purchase purpose",
                    recommended_ids=[],
                    evidence_ids=[],
                    questions=["What will you use the laptop for?"],
                )
            else:
                result = ReviewDecision(
                    decision="finish",
                    reason="purpose clarified",
                    recommended_ids=[row.candidate.candidate_id for row in chosen],
                    evidence_ids=[row.evidence_ids[0] for row in chosen],
                    questions=[],
                )
        else:
            assert schema is AnswerAudit
            result = AnswerAudit(
                verdict="valid",
                evidence_ids=[row["evidence_id"] for row in observation["items"]],
                issues=[],
            )
        return result, {"duration_ms": 1, "total_tokens": 10, "cost": None}

    monkeypatch.setattr(dag_agent, "request_structured", respond)
    return calls, seen


def test_claim_sets_lease_attempts_and_heartbeat_extends(repository, settings, shopping_request):
    created = submit_run(repository, settings, shopping_request)
    assert "lease_expires_at" not in created and created["attempts"] == 0
    claimed = repository.claim(lease_seconds=30)
    assert claimed["attempts"] == 1
    assert claimed["lease_expires_at"] > timestamp()
    public = repository.run(created["id"])
    assert "lease_expires_at" not in public and public["attempts"] == 1
    extended = repository.heartbeat(created["id"], claimed["claim_token"], lease_seconds=60)
    assert extended > claimed["lease_expires_at"]
    assert repository.reclaim_stale() == []
    with pytest.raises(Stopped):
        repository.heartbeat(created["id"], "wrong-token", lease_seconds=60)


def test_running_run_without_lease_is_reclaimed(repository, settings, shopping_request):
    created = submit_run(repository, settings, shopping_request)
    claimed = repository.claim(lease_seconds=30)
    with repository.transaction() as database:
        database.execute(update(Run).where(Run.id == created["id"]).values(lease_expires_at=None))
    assert repository.reclaim_stale() == [created["id"]]
    assert repository.run(created["id"])["status"] == "queued"
    with pytest.raises(Stopped):
        repository.finish(created["id"], claimed["claim_token"], "succeeded")
    again = repository.claim(lease_seconds=30)
    assert again["attempts"] == 2 and again["claim_token"] != claimed["claim_token"]


async def test_crash_mid_node_resumes_same_run_without_duplicate_work(
    repository, settings, shopping_request, monkeypatch
):
    original_report = Pipeline.report
    crashes = []

    async def crash_once(self, state):
        if not crashes:
            crashes.append(1)
            raise WorkerDeath()
        return await original_report(self, state)

    monkeypatch.setattr(Pipeline, "report", crash_once)
    run = submit_run(repository, settings, shopping_request)
    claimed = repository.claim(settings.lease_seconds)
    with pytest.raises(WorkerDeath):
        await execute_run(repository, settings, claimed)
    crashed = repository.run(run["id"])
    assert crashed["status"] == "running" and crashed["report"] is None
    assert repository.claim(settings.lease_seconds) is None
    assert repository.reclaim_stale() == []
    assert repository.reclaim_stale(now="9999-01-01T00:00:00+00:00") == [run["id"]]
    assert repository.run(run["id"])["status"] == "queued"
    assert any(row["kind"] == "reclaimed" for row in repository.events(run["id"]))
    resumed = repository.claim(settings.lease_seconds)
    assert resumed["attempts"] == 2 and resumed["claim_token"] != claimed["claim_token"]
    await execute_run(repository, settings, resumed)
    done = repository.run(run["id"])
    assert done["status"] in {"succeeded", "partial"} and done["report"], done["error"]
    assert done["report"]["run_id"] == run["id"]
    assert done["tool_calls"] == crashed["tool_calls"]
    events = repository.events(run["id"])
    for step in ("search", "details", "compare"):
        assert (
            sum(1 for row in events if row["kind"] == "step_started" and row["step_id"] == step)
            == 1
        )


async def test_crash_before_finish_reuses_completed_checkpoint(
    repository, settings, shopping_request, monkeypatch
):
    original_finish = repository.finish
    fired = []

    def finish_once(*args, **kwargs):
        if not fired:
            fired.append(1)
            raise WorkerDeath()
        return original_finish(*args, **kwargs)

    monkeypatch.setattr(repository, "finish", finish_once)
    run = submit_run(repository, settings, shopping_request)
    with pytest.raises(WorkerDeath):
        await execute_run(repository, settings, repository.claim(settings.lease_seconds))
    crashed = repository.run(run["id"])
    assert crashed["status"] == "running" and crashed["report"] is None
    assert repository.reclaim_stale(now="9999-01-01T00:00:00+00:00") == [run["id"]]
    await execute_run(repository, settings, repository.claim(settings.lease_seconds))
    done = repository.run(run["id"])
    assert done["status"] in {"succeeded", "partial"} and done["report"], done["error"]
    assert done["tool_calls"] == crashed["tool_calls"]
    events = repository.events(run["id"])
    assert sum(1 for row in events if row["kind"] == "step_started") == 4


async def test_cancel_stops_inflight_work_through_heartbeat(
    repository, settings, shopping_request, monkeypatch
):
    fast = settings.model_copy(update={"lease_seconds": 0.06})
    entered = asyncio.Event()
    cancelled = []

    async def hang(_adapter, _identifier):
        entered.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.append(1)
            raise

    monkeypatch.setattr(DemoAdapter, "details", hang)
    run = submit_run(repository, fast, shopping_request)
    task = asyncio.create_task(execute_run(repository, fast, repository.claim(fast.lease_seconds)))
    await asyncio.wait_for(entered.wait(), timeout=5)
    repository.cancel(run["id"])
    await asyncio.wait_for(task, timeout=5)
    assert cancelled == [1]
    result = repository.run(run["id"])
    assert result["status"] == "cancelled" and result["report"] is None


async def test_clarification_action_is_idempotent_and_resumes_same_run(
    repository, dag_settings, shopping_request, monkeypatch
):
    settings = live_settings(dag_settings)
    run = submit_run(repository, settings, shopping_request)
    calls, seen = mock_clarify_then_finish(monkeypatch, repository, shopping_request, run["id"])
    await execute_run(repository, settings, repository.claim(settings.lease_seconds))
    paused = repository.run(run["id"])
    assert paused["status"] == "waiting_for_input", paused["error"]
    assert paused["error"]["code"] == "clarification_required"
    assert "What will you use" in paused["error"]["message"]
    assert paused["attempts"] == 1 and repository.claim() is None
    assert repository.pending_actions(run["id"]) == []
    with pytest.raises(Conflict):
        repository.act(run["id"], "action-key-0001", "authorization_confirmed")

    queued = repository.act(
        run["id"], "action-key-0001", "clarification_answered", "  For study and coding  "
    )
    assert queued["status"] == "queued" and queued["error"] is None
    replay = repository.act(
        run["id"], "action-key-0001", "clarification_answered", "For study and coding"
    )
    assert replay["status"] == "queued"
    with pytest.raises(Conflict):
        repository.act(run["id"], "action-key-0001", "clarification_answered", "Other answer")
    with pytest.raises(Conflict):
        repository.act(run["id"], "action-key-0002", "clarification_answered", "Another answer")
    assert len(repository.pending_actions(run["id"])) == 1
    tool_calls_paused = paused["tool_calls"]

    claimed = repository.claim(settings.lease_seconds)
    assert claimed["id"] == run["id"] and claimed["attempts"] == 2
    await execute_run(repository, settings, claimed)
    done = repository.run(run["id"])
    assert done["status"] in {"succeeded", "partial"} and done["report"], done["error"]
    assert done["report"]["run_id"] == run["id"] and done["report"]["recommended_ids"]
    assert done["tool_calls"] == tool_calls_paused
    assert done["model_calls"] <= settings.max_model_calls
    assert seen["reviews"] == 2 and seen["feedback"][0] == ""
    assert "For study and coding" in seen["feedback"][1]
    assert calls == ["PlanProposal", "ReviewDecision", "PlanProposal", "ReviewDecision"]
    assert repository.pending_actions(run["id"]) == []
    with pytest.raises(Conflict):
        repository.act(run["id"], "action-key-0003", "clarification_answered", "too late")


async def test_authorization_confirmation_retries_blocked_step_in_same_run(
    repository, dag_settings, shopping_request, monkeypatch
):
    original_details = DemoAdapter.details
    denied = {"value": True}

    async def guarded_details(adapter, item_id):
        if denied["value"]:
            raise SourceError("authorization_denied", "offline authorization failure")
        return await original_details(adapter, item_id)

    monkeypatch.setattr(DemoAdapter, "details", guarded_details)
    run = submit_run(repository, dag_settings, shopping_request)
    await execute_run(repository, dag_settings, repository.claim(dag_settings.lease_seconds))
    paused = repository.run(run["id"])
    assert paused["status"] == "waiting_for_input", paused["error"]
    assert paused["error"]["code"] == "user_action_required"
    assert paused["report"] is None
    tool_calls_paused = paused["tool_calls"]
    with pytest.raises(Conflict):
        repository.act(run["id"], "confirm-key-0001", "clarification_answered", "some answer")

    denied["value"] = False
    queued = repository.act(run["id"], "confirm-key-0001", "authorization_confirmed")
    assert queued["status"] == "queued" and queued["error"] is None
    claimed = repository.claim(dag_settings.lease_seconds)
    assert claimed["id"] == run["id"] and claimed["attempts"] == 2
    await execute_run(repository, dag_settings, claimed)
    done = repository.run(run["id"])
    assert done["status"] == "partial" and done["report"], done["error"]
    assert done["report"]["recommended_ids"]
    assert done["tool_calls"] > tool_calls_paused
    steps = [row["payload"] for row in repository.execution(run["id"]) if row["kind"] == "step"]
    detail_steps = [row for row in steps if row["step_id"].startswith("detail")]
    blocked = {row["step_id"] for row in detail_steps if row["status"] == "blocked"}
    assert len(blocked) == 6
    retried = [
        row["step_id"]
        for row in detail_steps
        if row["status"] == "succeeded" and row["step_id"] in blocked
    ]
    assert sorted(retried) == sorted(blocked)
    assert any(row["step_id"] == "compare" and row["status"] == "succeeded" for row in steps)
    assert done["tool_calls"] <= dag_settings.max_tool_calls
    assert tool_calls_paused <= 1


async def test_action_api_validates_input_and_is_idempotent(
    repository, dag_settings, shopping_request, monkeypatch
):
    settings = live_settings(dag_settings)
    run = submit_run(repository, settings, shopping_request)
    mock_clarify_then_finish(monkeypatch, repository, shopping_request, run["id"])
    await execute_run(repository, settings, repository.claim(settings.lease_seconds))
    path = f"/api/v1/runs/{run['id']}/actions"
    with TestClient(create_app(settings, repository)) as client:
        assert (
            client.post(
                path,
                json={"kind": "clarification_answered", "answers": "study"},
                headers={"Idempotency-Key": "short"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/runs/missing/actions",
                json={"kind": "clarification_answered", "answers": "study"},
                headers={"Idempotency-Key": "action-key-0001"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                path,
                json={"kind": "clarification_answered", "answers": "   "},
                headers={"Idempotency-Key": "action-key-0001"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                path,
                json={"kind": "authorization_confirmed", "answers": "extra"},
                headers={"Idempotency-Key": "action-key-0001"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                path,
                json={"kind": "authorization_confirmed"},
                headers={"Idempotency-Key": "action-key-0001"},
            ).status_code
            == 409
        )
        first = client.post(
            path,
            json={"kind": "clarification_answered", "answers": "study"},
            headers={"Idempotency-Key": "action-key-0001"},
        )
        assert first.status_code == 201
        assert first.json()["status"] == "queued" and first.json()["error"] is None
        assert "lease_expires_at" not in first.json()
        replay = client.post(
            path,
            json={"kind": "clarification_answered", "answers": "study"},
            headers={"Idempotency-Key": "action-key-0001"},
        )
        assert replay.status_code == 201 and replay.json()["status"] == "queued"
        assert (
            client.post(
                path,
                json={"kind": "clarification_answered", "answers": "different"},
                headers={"Idempotency-Key": "action-key-0001"},
            ).status_code
            == 409
        )
