import asyncio
import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from tests.conftest import submit_run
from worthpilot import dag_agent, pipeline
from worthpilot.adapters import DemoAdapter, EbayAdapter, SourceError
from worthpilot.api import create_app
from worthpilot.dag_agent import DagShoppingAgent, PlanProposal, ReviewDecision, template_plan
from worthpilot.evidence_store import AnswerAudit
from worthpilot.persistence import ExecutionRecord, NotFound, Repository, Stopped
from worthpilot.pipeline import Pipeline, execute_run


@pytest.fixture(autouse=True)
def prohibit_external_calls(monkeypatch):
    async def forbidden_network(*arguments, **keywords):
        pytest.fail("Security integration tests must not make network requests")

    async def forbidden_model(*arguments, **keywords):
        pytest.fail("Security integration tests require an explicit offline model stub")

    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden_network)
    monkeypatch.setattr(dag_agent, "request_structured", forbidden_model)


@pytest.fixture
def security_settings(settings):
    return settings.model_copy(update={"agent_engine": "dag"})


async def run_revision(repository, settings, request, **options):
    submitted = submit_run(repository, settings, request, **options)
    claimed = repository.claim()
    assert claimed is not None and claimed["id"] == submitted["id"]
    await execute_run(repository, settings, claimed)
    return repository.run(submitted["id"])


def outcomes(repository, run_id):
    return {
        row["payload"]["step_id"]: row["payload"]
        for row in repository.execution(run_id)
        if row["kind"] == "step"
    }


def model_settings(settings):
    return settings.model_copy(
        update={
            "model_mode": "live",
            "allow_model_calls": True,
            "model_name": "offline-security-model",
            "openai_api_key": SecretStr("offline-key"),
        }
    )


def live_data_settings(settings):
    return settings.model_copy(
        update={
            "data_mode": "live",
            "allow_ebay_calls": True,
            "ebay_access_approved": True,
            "ebay_storage_approved": True,
            "ebay_access_token": SecretStr("offline-token"),
        }
    )


def stub_model(monkeypatch, proposal=None):
    calls = []

    async def respond(settings, schema, prompt, observation):
        calls.append(schema.__name__)
        if schema is PlanProposal:
            result = proposal or PlanProposal.model_validate(template_plan("laptop").model_dump())
        elif schema is ReviewDecision:
            result = ReviewDecision(
                decision="finish",
                reason="Offline security review",
                recommended_ids=[],
                evidence_ids=[],
                questions=[],
            )
        else:
            assert schema is AnswerAudit
            result = AnswerAudit(
                verdict="valid",
                evidence_ids=[row["evidence_id"] for row in observation["items"]],
                issues=[],
            )
        return result, {"duration_ms": 1, "total_tokens": 1, "cost": None}

    monkeypatch.setattr(dag_agent, "request_structured", respond)
    return calls


@pytest.mark.parametrize("action", ["cancel", "supersede"])
async def test_execution_record_commit_serializes_with_cancellation(
    repository, security_settings, shopping_request, monkeypatch, action
):
    submitted = submit_run(repository, security_settings, shopping_request)
    claimed = repository.claim()
    active_checked = asyncio.Event()
    release_write = threading.Event()
    loop = asyncio.get_running_loop()
    original_active = repository._active

    def pause_after_active(database, run_id, token):
        result = original_active(database, run_id, token)
        loop.call_soon_threadsafe(active_checked.set)
        assert release_write.wait(3)
        return result

    monkeypatch.setattr(repository, "_active", pause_after_active)

    def record():
        try:
            repository.record_execution(
                submitted["id"], claimed["claim_token"], "plan", {"steps": [], "round": 0}
            )
        except Stopped:
            return "stopped"
        return "recorded"

    record_task = asyncio.create_task(asyncio.to_thread(record))
    await asyncio.wait_for(active_checked.wait(), 2)
    if action == "cancel":
        mutation = asyncio.create_task(asyncio.to_thread(repository.cancel, submitted["id"]))
    else:
        mutation = asyncio.create_task(
            asyncio.to_thread(
                submit_run,
                repository,
                security_settings,
                shopping_request,
                submitted["session_id"],
                1,
                "superseding-security-revision",
            )
        )
    mutated_before_write = False
    try:
        await asyncio.wait_for(asyncio.shield(mutation), 0.2)
        mutated_before_write = True
    except TimeoutError:
        pass
    finally:
        release_write.set()
    await asyncio.wait_for(asyncio.gather(record_task, mutation), 3)
    assert repository.run(submitted["id"])["status"] == "cancelled"
    if mutated_before_write:
        assert repository.execution(submitted["id"]) == [], (
            "Cancellation/revision committed before the execution-record INSERT, "
            "but the inactive run still accepted a late record"
        )


@pytest.mark.parametrize("action", ["cancel", "supersede", "delete"])
async def test_concurrent_detail_completions_cannot_publish_after_stop(
    repository, security_settings, shopping_request, monkeypatch, action
):
    entered = asyncio.Event()
    release = asyncio.Event()
    active = 0
    original_details = DemoAdapter.details

    async def paused_details(adapter, identifier):
        nonlocal active
        active += 1
        if active == 3:
            entered.set()
        await release.wait()
        return await original_details(adapter, identifier)

    monkeypatch.setattr(DemoAdapter, "details", paused_details)
    submitted = submit_run(repository, security_settings, shopping_request)
    task = asyncio.create_task(execute_run(repository, security_settings, repository.claim()))
    await asyncio.wait_for(entered.wait(), 3)
    if action == "delete":
        repository.delete_session(submitted["session_id"])
    elif action == "supersede":
        submit_run(
            repository,
            security_settings,
            shopping_request,
            session_id=submitted["session_id"],
            revision=1,
            key="parallel-supersede",
        )
    else:
        repository.cancel(submitted["id"])
    release.set()
    await asyncio.wait_for(task, 3)
    if action == "delete":
        with pytest.raises(NotFound):
            repository.execution(submitted["id"])
        with pytest.raises(NotFound):
            repository.evidence(submitted["id"])
    else:
        final = repository.run(submitted["id"])
        assert final["status"] == "cancelled" and final["report"] is None
        assert final["tool_calls"] == 4
        assert repository.evidence(submitted["id"]) == []
        assert set(outcomes(repository, submitted["id"])) == {"search"}


async def test_cancelled_model_response_does_not_start_tools_or_persist_plan(
    repository, security_settings, shopping_request, monkeypatch
):
    entered = asyncio.Event()
    release = asyncio.Event()
    settings = model_settings(security_settings)

    async def delayed_model(settings, schema, prompt, observation):
        entered.set()
        await release.wait()
        return PlanProposal.model_validate(template_plan("laptop").model_dump()), {
            "duration_ms": 1,
            "total_tokens": 1,
            "cost": None,
        }

    monkeypatch.setattr(dag_agent, "request_structured", delayed_model)
    submitted = submit_run(repository, settings, shopping_request)
    task = asyncio.create_task(execute_run(repository, settings, repository.claim()))
    await asyncio.wait_for(entered.wait(), 3)
    repository.cancel(submitted["id"])
    release.set()
    await asyncio.wait_for(task, 3)
    final = repository.run(submitted["id"])
    assert final["status"] == "cancelled" and final["report"] is None
    assert final["tool_calls"] == 0 and final["model_calls"] == 1
    assert repository.execution(submitted["id"]) == []


@pytest.mark.parametrize("action", ["cancel", "supersede"])
async def test_cancelled_cached_evidence_copy_cannot_write_into_old_revision(
    repository, security_settings, shopping_request, monkeypatch, action
):
    first = await run_revision(repository, security_settings, shopping_request)
    entered = asyncio.Event()
    finished = asyncio.Event()
    release = threading.Event()
    lock = threading.Lock()
    started_count = 0
    finished_count = 0
    loop = asyncio.get_running_loop()
    original_save = repository.save_evidence

    def delayed_copy(evidence, token):
        nonlocal started_count, finished_count
        with lock:
            started_count += 1
            if started_count == 3:
                loop.call_soon_threadsafe(entered.set)
        try:
            assert release.wait(3)
            original_save(evidence, token)
        finally:
            with lock:
                finished_count += 1
                if finished_count == 3:
                    loop.call_soon_threadsafe(finished.set)

    monkeypatch.setattr(repository, "save_evidence", delayed_copy)
    second = submit_run(
        repository,
        security_settings,
        shopping_request,
        session_id=first["session_id"],
        revision=1,
        key="cancel-cache-copy",
    )
    task = asyncio.create_task(execute_run(repository, security_settings, repository.claim()))
    await asyncio.wait_for(entered.wait(), 3)
    if action == "cancel":
        repository.cancel(second["id"])
    else:
        submit_run(
            repository,
            security_settings,
            shopping_request,
            session_id=first["session_id"],
            revision=2,
            key="supersede-cache-copy",
        )
    release.set()
    await asyncio.wait_for(asyncio.gather(task, finished.wait()), 3)
    final = repository.run(second["id"])
    assert final["status"] == "cancelled" and final["report"] is None
    assert final["tool_calls"] == final["model_calls"] == 0
    assert repository.evidence(second["id"]) == []
    assert set(outcomes(repository, second["id"])) == {"search"}


async def test_reused_evidence_preserves_original_expiry_and_cached_output(
    repository, security_settings, shopping_request
):
    first = await run_revision(repository, security_settings, shopping_request)
    old_rows = {row["facts"]["candidate_id"]: row for row in repository.evidence(first["id"])}
    old_results = outcomes(repository, first["id"])
    second = await run_revision(
        repository,
        security_settings,
        shopping_request.model_copy(update={"minimum_ram_gb": 32}),
        session_id=first["session_id"],
        revision=1,
        key="preserve-original-expiry",
    )
    assert second["tool_calls"] == 0
    new_results = outcomes(repository, second["id"])
    for row in repository.evidence(second["id"]):
        previous = old_rows[row["facts"]["candidate_id"]]
        assert row["run_id"] == second["id"] and row["evidence_id"] != previous["evidence_id"]
        assert row["expires_at"] == previous["expires_at"]
        assert row["collected_at"] == previous["collected_at"]
    for identifier, result in new_results.items():
        if result["reused"]:
            assert result["output"] == old_results[identifier]["output"]
            assert result["expires_at"] == old_results[identifier]["expires_at"]


@pytest.mark.parametrize("expired_step,expected_calls", [("search", 7), ("detail_0", 1)])
async def test_expired_persisted_step_executes_again_in_new_revision(
    repository, security_settings, shopping_request, expired_step, expected_calls
):
    first = await run_revision(repository, security_settings, shopping_request)
    with repository.transaction() as database:
        records = database.scalars(
            select(ExecutionRecord).where(
                ExecutionRecord.run_id == first["id"],
                ExecutionRecord.kind == "step",
            )
        )
        for row in records:
            if row.payload["step_id"] == expired_step:
                row.payload = {
                    **row.payload,
                    "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
                }
    second = await run_revision(
        repository,
        security_settings,
        shopping_request,
        session_id=first["session_id"],
        revision=1,
        key="expired-step",
    )
    assert second["tool_calls"] == expected_calls
    assert outcomes(repository, second["id"])[expired_step]["reason"] == "expired"
    assert not outcomes(repository, second["id"])["compare"]["reused"]


async def test_expired_nested_evidence_caps_cache_ttl_and_is_refetched(
    repository, security_settings, shopping_request, monkeypatch
):
    original_clock = pipeline.utcnow
    monkeypatch.setattr(pipeline, "utcnow", lambda: original_clock() - timedelta(hours=1))
    first = await run_revision(repository, security_settings, shopping_request)
    detail_results = [
        row
        for row in outcomes(repository, first["id"]).values()
        if row["tool_name"] == "commerce_get_details"
    ]
    assert all(
        datetime.fromisoformat(row["expires_at"]) < original_clock() for row in detail_results
    )
    monkeypatch.setattr(pipeline, "utcnow", original_clock)
    second = await run_revision(
        repository,
        security_settings,
        shopping_request,
        session_id=first["session_id"],
        revision=1,
        key="expired-evidence",
    )
    assert second["tool_calls"] == 6
    assert outcomes(repository, second["id"])["search"]["reused"]
    assert all(
        datetime.fromisoformat(row["expires_at"]) > original_clock()
        for row in repository.evidence(second["id"])
    )


async def test_new_session_does_not_reuse_other_session_steps(
    repository, security_settings, shopping_request
):
    first = await run_revision(repository, security_settings, shopping_request)
    second = await run_revision(repository, security_settings, shopping_request)
    assert second["session_id"] != first["session_id"]
    assert second["tool_calls"] == 7
    assert not any(row["reused"] for row in outcomes(repository, second["id"]).values())
    assert repository.previous_execution(second["id"]) == []


async def test_foreign_owner_cannot_read_execution_plan_or_cache(
    repository, security_settings, shopping_request
):
    first = await run_revision(repository, security_settings, shopping_request)
    foreign = Repository(security_settings.database_url, owner_id="foreign-owner")
    try:
        for operation in (foreign.execution, foreign.previous_execution, foreign.evidence):
            with pytest.raises(NotFound):
                operation(first["id"])
        with TestClient(create_app(security_settings, foreign)) as client:
            for suffix in ("execution", "plan"):
                assert client.get(f"/api/v1/runs/{first['id']}/{suffix}").status_code == 404
    finally:
        foreign.engine.dispose()


async def test_live_cache_defaults_off_and_policy_opt_in_is_explicit(
    repository, security_settings, shopping_request
):
    settings = live_data_settings(security_settings)
    submitted = submit_run(repository, settings, shopping_request)
    claimed = repository.claim()
    assert claimed["id"] == submitted["id"]
    agent = DagShoppingAgent(Pipeline(repository, settings, claimed, object()))
    assert not settings.allow_live_cache
    assert not any(spec.reusable for spec in agent.tools().values())
    allowed = settings.model_copy(update={"allow_live_cache": True})
    allowed_agent = DagShoppingAgent(Pipeline(repository, allowed, claimed, object()))
    assert allowed_agent.tools()["commerce_search"].reusable
    assert allowed_agent.tools()["commerce_get_details"].reusable
    assert not allowed_agent.tools()["compare_candidates"].reusable


async def test_live_failure_cannot_fall_back_to_same_session_demo_cache(
    repository, security_settings, shopping_request, monkeypatch
):
    first = await run_revision(repository, security_settings, shopping_request)
    calls = []

    async def unavailable(adapter, request, query=None):
        calls.append("live_search")
        raise SourceError("unavailable", "offline unavailable")

    def forbidden_demo(*arguments, **keywords):
        pytest.fail("Live failures must never instantiate a demo adapter")

    monkeypatch.setattr(EbayAdapter, "search", unavailable)
    monkeypatch.setattr(pipeline, "DemoAdapter", forbidden_demo)
    second = await run_revision(
        repository,
        live_data_settings(security_settings),
        shopping_request,
        session_id=first["session_id"],
        revision=1,
        key="live-no-demo-cache",
    )
    assert calls == ["live_search", "live_search"]
    assert second["model_calls"] == 0
    assert repository.evidence(second["id"]) == []
    assert not any(row["reused"] for row in outcomes(repository, second["id"]).values())
    assert second["report"] is None or not second["report"]["recommended_ids"]


@pytest.mark.parametrize(
    "blocked_field",
    ["allow_model_calls", "allow_ebay_calls", "ebay_storage_approved", "ebay_access_approved"],
)
async def test_unapproved_live_configuration_blocks_before_any_attempt(
    repository, security_settings, shopping_request, blocked_field
):
    settings = model_settings(live_data_settings(security_settings)).model_copy(
        update={blocked_field: False}
    )
    submitted = submit_run(repository, settings, shopping_request)
    assert submitted["status"] == "blocked"
    assert submitted["tool_calls"] == submitted["model_calls"] == 0
    assert repository.claim() is None
    assert repository.execution(submitted["id"]) == []


@pytest.mark.parametrize("malformation", ["cycle", "foreign_ref", "attribute_path"])
async def test_malformed_model_plan_is_rejected_before_template_execution(
    repository, security_settings, shopping_request, monkeypatch, malformation
):
    document = template_plan("laptop").model_dump()
    if malformation == "cycle":
        document["steps"][0]["depends_on"] = ["detail_0"]
    elif malformation == "foreign_ref":
        document["steps"][1]["arguments"]["item_ids"]["$ref"]["step_id"] = "other_session"
    else:
        document["steps"][1]["arguments"]["item_ids"]["$ref"]["path"] = ["__dict__"]
    proposal = PlanProposal.model_validate(document)
    calls = stub_model(monkeypatch, proposal)
    final = await run_revision(repository, model_settings(security_settings), shopping_request)
    assert final["report"], final["error"]
    assert final["tool_calls"] == 7
    assert calls == ["PlanProposal", "ReviewDecision", "AnswerAudit"]
    plans = [row["payload"] for row in repository.execution(final["id"]) if row["kind"] == "plan"]
    assert len(plans) == 1 and plans[0]["origin"] == "template"
    assert any("not successful model planning" in note for note in final["report"]["limitations"])


@pytest.mark.parametrize("error_code", ["model_failed", "authentication_missing"])
async def test_model_gateway_failure_never_enters_template_or_tools(
    repository, security_settings, shopping_request, monkeypatch, error_code
):
    calls = []

    async def failed_model(*arguments):
        calls.append(error_code)
        raise SourceError(error_code, "offline model gateway failure")

    monkeypatch.setattr(dag_agent, "request_structured", failed_model)
    final = await run_revision(repository, model_settings(security_settings), shopping_request)
    assert final["report"] is None and final["tool_calls"] == 0 and final["model_calls"] == 1
    assert calls == [error_code]
    assert repository.execution(final["id"]) == []
    assert repository.evidence(final["id"]) == []


async def test_tool_budget_stop_does_not_start_another_model_call(
    repository, security_settings, shopping_request, monkeypatch
):
    calls = stub_model(monkeypatch)
    settings = model_settings(security_settings).model_copy(update={"max_tool_calls": 1})
    final = await run_revision(repository, settings, shopping_request)
    assert final["tool_calls"] == 1
    records = repository.execution(final["id"])
    assert next(row for row in records if row["kind"] == "stop")["payload"]["reason"] == (
        "tool_budget_exhausted"
    )
    assert calls == ["PlanProposal"], (
        "The harness stopped for exhausted tool budget but initiated a paid model audit afterward"
    )
    audit = next(row for row in records if row["kind"] == "audit")["payload"]
    assert audit["method"] == "rules_fallback" and audit["verdict"] == "valid"


@pytest.mark.parametrize("decision", ["stop", "replan"])
async def test_terminal_review_stop_uses_rules_without_additional_model_audit(
    repository, security_settings, shopping_request, monkeypatch, decision
):
    calls = []

    async def respond(settings, schema, prompt, observation):
        calls.append(schema.__name__)
        if schema is PlanProposal:
            result = PlanProposal.model_validate(template_plan("laptop").model_dump())
        elif schema is ReviewDecision:
            result = ReviewDecision(
                decision=decision,
                reason="Offline terminal-stop review",
                recommended_ids=[],
                evidence_ids=[],
                questions=[],
            )
        else:
            pytest.fail("A terminal stop must not invoke a model answer audit")
        return result, {"duration_ms": 1, "total_tokens": 1, "cost": None}

    monkeypatch.setattr(dag_agent, "request_structured", respond)
    final = await run_revision(repository, model_settings(security_settings), shopping_request)
    records = repository.execution(final["id"])
    stop = next(row for row in records if row["kind"] == "stop")["payload"]
    if decision == "replan":
        assert stop["reason"] == "no_progress"
        assert calls == ["PlanProposal", "ReviewDecision", "PlanProposal"]
    else:
        assert calls == ["PlanProposal", "ReviewDecision"]
    assert final["report"] is not None and final["report"]["recommended_ids"] == []
    assert final["model_calls"] == len(calls)
    assert final["tool_calls"] == 7
    assert len(repository.evidence(final["id"])) == 6
    audit = next(row for row in records if row["kind"] == "audit")["payload"]
    assert audit["method"] == "rules_fallback" and audit["verdict"] == "valid"
