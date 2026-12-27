import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.conftest import submit_run
from worthpilot.domain import DecisionReport, Evidence
from worthpilot.persistence import BudgetExceeded, Conflict, NotFound, Repository, Stopped
from worthpilot.pipeline import execute_run
from worthpilot.verification import validate_report


@pytest.mark.parametrize("action", ["cancel", "delete"])
async def test_inflight_result_cannot_publish_after_stop(
    repository, settings, shopping_request, monkeypatch, action
):
    from worthpilot.adapters import DemoAdapter

    entered = asyncio.Event()
    released = asyncio.Event()
    original_details = DemoAdapter.details

    async def paused_details(adapter, item_id):
        entered.set()
        await released.wait()
        return await original_details(adapter, item_id)

    monkeypatch.setattr(DemoAdapter, "details", paused_details)
    created = submit_run(repository, settings, shopping_request)
    task = asyncio.create_task(execute_run(repository, settings, repository.claim()))
    await asyncio.wait_for(entered.wait(), timeout=5)
    if action == "cancel":
        repository.cancel(created["id"])
    else:
        repository.delete_session(created["session_id"])
    released.set()
    await asyncio.wait_for(task, timeout=5)
    if action == "cancel":
        result = repository.run(created["id"])
        assert result["status"] == "cancelled" and result["report"] is None
        assert result["tool_calls"] == 2
        assert repository.evidence(created["id"]) == []
    else:
        with pytest.raises(NotFound):
            repository.run(created["id"])
        with sqlite3.connect(settings.storage / "checkpoints.sqlite3") as connection:
            assert (
                connection.execute(
                    "SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (created["id"],)
                ).fetchone()[0]
                == 0
            )


async def test_real_fixture_pipeline_persists_report_events_and_checkpoints(
    repository, settings, shopping_request
):
    submitted = submit_run(repository, settings, shopping_request)
    claimed = repository.claim()
    assert claimed["id"] == submitted["id"]
    assert repository.claim() is None
    await execute_run(repository, settings, claimed)
    result = repository.run(submitted["id"])
    assert result["status"] == "partial"
    assert result["report"]["recommended_ids"] == ["demo-aurora-16", "demo-pine-32"]
    assert result["tool_calls"] == 7 and result["model_calls"] == 0
    assert len(repository.evidence(result["id"])) == 6
    events = repository.events(result["id"])
    assert [event["step_id"] for event in events if event["kind"] == "step_succeeded"] == [
        "search",
        "details",
        "compare",
        "report",
    ]
    with sqlite3.connect(settings.storage / "checkpoints.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] > 0
    reopened = Repository(settings.database_url)
    assert reopened.run(result["id"])["report"] == result["report"]
    reopened.engine.dispose()


@pytest.mark.parametrize(
    ("scenario", "status", "calls", "evidence_count"),
    [
        ("source_failure", "failed", 2, 0),
        ("partial", "partial", 8, 5),
        ("empty", "succeeded", 1, 0),
        ("stale", "partial", 7, 6),
    ],
)
async def test_failure_scenarios_are_bounded(
    repository, settings, shopping_request, scenario, status, calls, evidence_count
):
    settings = settings.model_copy(update={"demo_scenario": scenario})
    result = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    result = repository.run(result["id"])
    assert result["status"] == status
    assert result["tool_calls"] == calls
    assert len(repository.evidence(result["id"])) == evidence_count
    if scenario in {"empty", "stale"}:
        assert result["report"]["recommended_ids"] == []
    if scenario == "source_failure":
        assert not any(event["step_id"] == "compare" for event in repository.events(result["id"]))


async def test_shared_budget_stops_additional_details(repository, settings, shopping_request):
    settings = settings.model_copy(update={"max_tool_calls": 2})
    submitted = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    result = repository.run(submitted["id"])
    assert result["tool_calls"] == 2
    assert result["status"] == "partial"
    assert len(result["report"]["comparisons"]) == 1


def test_atomic_reservation_never_exceeds_budget(repository, settings, shopping_request):
    submit_run(repository, settings, shopping_request)
    claimed = repository.claim()

    def reserve(_index):
        try:
            repository.reserve(claimed["id"], claimed["claim_token"], "tool", 4)
            return True
        except BudgetExceeded:
            return False

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sum(pool.map(reserve, range(12))) == 4
    assert repository.run(claimed["id"])["tool_calls"] == 4


def test_idempotency_revision_and_late_writes(repository, settings, shopping_request):
    original = submit_run(repository, settings, shopping_request)
    duplicate = submit_run(repository, settings, shopping_request, original["session_id"])
    assert duplicate["id"] == original["id"]
    with pytest.raises(Conflict):
        submit_run(
            repository,
            settings,
            shopping_request.model_copy(update={"minimum_ram_gb": 32}),
            original["session_id"],
        )
    claimed = repository.claim()
    newer = submit_run(
        repository,
        settings,
        shopping_request,
        original["session_id"],
        revision=1,
        key="new-revision-key",
    )
    assert newer["revision"] == 2
    assert repository.run(original["id"])["status"] == "cancelled"
    with pytest.raises(Stopped):
        repository.finish(original["id"], claimed["claim_token"], "succeeded")
    with pytest.raises(Conflict):
        submit_run(
            repository,
            settings,
            shopping_request,
            original["session_id"],
            revision=0,
            key="stale-revision-key",
        )


async def test_condition_update_is_full_rerun_not_fake_cache(
    repository, settings, shopping_request
):
    first = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    updated = shopping_request.model_copy(update={"minimum_ram_gb": 32})
    second = submit_run(
        repository, settings, updated, first["session_id"], revision=1, key="ram-change-key"
    )
    await execute_run(repository, settings, repository.claim())
    latest = repository.run(second["id"])
    assert latest["report"]["recommended_ids"] == ["demo-pine-32"]
    assert latest["tool_calls"] == 7
    assert len(repository.run(first["id"])["report"]["recommended_ids"]) == 2
    assert {row["evidence_id"] for row in repository.evidence(first["id"])}.isdisjoint(
        row["evidence_id"] for row in repository.evidence(second["id"])
    )


def test_cancellation_and_restart_do_not_reset_budget(repository, settings, shopping_request):
    created = submit_run(repository, settings, shopping_request)
    claimed = repository.claim()
    repository.reserve(created["id"], claimed["claim_token"], "tool", 12)
    assert repository.reclaim_stale() == []
    assert repository.reclaim_stale(now="9999-01-01T00:00:00+00:00") == [created["id"]]
    result = repository.run(created["id"])
    assert result["status"] == "queued" and result["tool_calls"] == 1
    again = repository.claim()
    assert again["id"] == created["id"] and again["claim_token"] != claimed["claim_token"]
    with pytest.raises(Stopped):
        repository.finish(created["id"], claimed["claim_token"], "succeeded")
    with pytest.raises(Stopped):
        repository.heartbeat(created["id"], claimed["claim_token"])


def test_owner_boundaries_and_deleted_sessions(repository, settings, shopping_request):
    result = submit_run(repository, settings, shopping_request)
    other = Repository(settings.database_url, owner_id="other-owner")
    assert other.sessions() == []
    for read in (other.run, other.evidence, other.events, other.cancel):
        with pytest.raises(NotFound):
            read(result["id"])
    with pytest.raises(NotFound):
        other.session(result["session_id"])
    other.engine.dispose()
    claimed = repository.claim()
    repository.delete_session(result["session_id"])
    with pytest.raises(Stopped):
        repository.finish(result["id"], claimed["claim_token"], "succeeded")


@pytest.mark.parametrize("tamper", ["price", "url", "scope", "recommended", "ram", "status"])
async def test_unsupported_report_facts_rejected(repository, settings, shopping_request, tamper):
    created = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    report = repository.run(created["id"])["report"]
    evidence = [Evidence.model_validate(row) for row in repository.evidence(created["id"])]
    if tamper == "price":
        report["comparisons"][0]["candidate"]["offer"]["price"] = "0.01"
    elif tamper == "url":
        report["comparisons"][0]["candidate"]["offer"]["url"] = "https://attacker.invalid"
    elif tamper == "scope":
        evidence[0].owner_id = "someone-else"
    elif tamper == "recommended":
        report["recommended_ids"] = ["invented-candidate"]
    elif tamper == "ram":
        report["comparisons"][0]["candidate"]["ram_gb"] = 256
    else:
        original = report["comparisons"][0]["status"]
        report["comparisons"][0]["status"] = "passed" if original != "passed" else "failed"
    with pytest.raises(ValueError):
        validate_report(DecisionReport.model_validate(report), evidence, repository.owner_id)


@pytest.mark.parametrize(
    "tamper", ["unknown_candidate", "wrong_item", "missing_with_ids", "compared_empty", "duplicate"]
)
async def test_untraceable_coverage_rejected(repository, settings, shopping_request, tamper):
    settings = settings.model_copy(update={"agent_engine": "dag"})
    created = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    report = repository.run(created["id"])["report"]
    evidence = [Evidence.model_validate(row) for row in repository.evidence(created["id"])]
    assert report["coverage"]
    coverage = report["coverage"]
    if tamper == "unknown_candidate":
        coverage[0]["candidate_ids"] = ["invented-candidate"]
    elif tamper == "wrong_item":
        coverage[0]["item_id"] = "some-other-item"
    elif tamper == "missing_with_ids":
        coverage[0]["status"] = "missing"
    elif tamper == "compared_empty":
        coverage[0]["candidate_ids"] = []
    else:
        coverage.append(dict(coverage[0]))
    with pytest.raises(ValueError):
        validate_report(DecisionReport.model_validate(report), evidence, repository.owner_id)


async def test_modes_never_silently_fallback(repository, settings, shopping_request):
    run = submit_run(repository, settings, shopping_request)
    await execute_run(
        repository, settings.model_copy(update={"data_mode": "live"}), repository.claim()
    )
    result = repository.run(run["id"])
    assert result["status"] == "blocked" and result["tool_calls"] == 0
    assert repository.evidence(run["id"]) == []


async def test_live_model_failure_preserves_comparison_without_fake_recommendations(
    repository, settings, shopping_request, monkeypatch
):
    from pydantic import SecretStr

    from worthpilot import agent

    settings = settings.model_copy(
        update={
            "model_mode": "live",
            "model_name": "test-model",
            "allow_model_calls": True,
            "openai_api_key": SecretStr("test-only-not-a-real-secret"),
        }
    )

    async def fail(_settings, observation):
        if observation["turn"] == 1:
            result = agent.AgentAction(
                action="search",
                query="laptop",
                item_ids=[],
                recommended_ids=[],
                evidence_ids=[],
                rationale="offline test",
            )
        elif observation["turn"] == 2:
            result = agent.AgentAction(
                action="details",
                query=None,
                item_ids=[row["id"] for row in observation["search_results"]][:4],
                recommended_ids=[],
                evidence_ids=[],
                rationale="offline test",
            )
        else:
            raise RuntimeError("private-provider-error-should-not-leak")
        return result, {"duration_ms": 1}

    monkeypatch.setattr(agent, "request_action", fail)
    run = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    result = repository.run(run["id"])
    assert result["status"] == "failed"
    assert result["report"] is None
    assert len(repository.evidence(result["id"])) == 4
    assert result["model_calls"] == 3 and result["model_mode"] == "live"
    assert "private-provider-error" not in json.dumps(result)
