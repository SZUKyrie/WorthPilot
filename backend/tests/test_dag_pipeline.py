import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.conftest import submit_run
from worthpilot import dag_agent
from worthpilot.adapters import DemoAdapter, SourceError
from worthpilot.api import create_app
from worthpilot.dag_agent import PlanProposal, ReviewDecision, template_plan
from worthpilot.domain import Evidence
from worthpilot.evidence_store import AnswerAudit
from worthpilot.persistence import NotFound, Repository
from worthpilot.pipeline import execute_run
from worthpilot.verification import compare


@pytest.fixture
def dag_settings(settings):
    return settings.model_copy(update={"agent_engine": "dag"})


async def execute(repository, settings, request, **kwargs):
    run = submit_run(repository, settings, request, **kwargs)
    await execute_run(repository, settings, repository.claim())
    return repository.run(run["id"])


def live_settings(settings):
    return settings.model_copy(
        update={
            "model_mode": "live",
            "allow_model_calls": True,
            "model_name": "offline-dag-model",
            "openai_api_key": SecretStr("offline-key"),
        }
    )


def mock_model(
    monkeypatch,
    repository,
    request,
    review_action="finish",
    invalid_plan=False,
    audit_verdict="valid",
):
    calls = []

    async def respond(_settings, schema, _prompt, observation):
        calls.append(schema.__name__)
        if schema is PlanProposal:
            if invalid_plan:
                raise SourceError("model_invalid_output", "offline invalid plan")
            result = PlanProposal.model_validate(template_plan("laptop").model_dump())
        elif schema is ReviewDecision:
            run = repository.session(repository.sessions()[0]["id"])["runs"][0]
            comparisons = [
                compare(request, Evidence.model_validate(row))
                for row in repository.evidence(run["id"])
            ]
            chosen = [result for result in comparisons if result.status == "passed"][:3]
            result = ReviewDecision(
                decision=review_action,
                reason="offline reviewer response",
                recommended_ids=[row.candidate.candidate_id for row in chosen]
                if review_action == "finish"
                else [],
                evidence_ids=[row.evidence_ids[0] for row in chosen]
                if review_action == "finish"
                else [],
                questions=["请确认需要哪种用途"] if review_action == "clarify" else [],
            )
        else:
            assert schema is AnswerAudit
            result = AnswerAudit(
                verdict=audit_verdict,
                evidence_ids=[row["evidence_id"] for row in observation["items"]],
                issues=[],
            )
        return result, {"duration_ms": 1, "total_tokens": 10, "cost": None}

    monkeypatch.setattr(dag_agent, "request_structured", respond)
    return calls


async def test_default_engine_is_dag_and_template_uses_real_executor(
    repository, dag_settings, shopping_request
):
    from worthpilot.config import Settings

    assert Settings(_env_file=None).agent_engine == "dag"
    run = await execute(repository, dag_settings, shopping_request)
    assert run["status"] == "partial", run["error"]
    assert run["tool_calls"] == 7 and run["model_calls"] == 0
    assert run["report"]["recommended_ids"] == ["demo-aurora-16", "demo-pine-32"]
    records = repository.execution(run["id"])
    plan = next(row["payload"] for row in records if row["kind"] == "plan")
    assert plan["origin"] == "template" and len(plan["steps"]) == 8
    steps = [row["payload"] for row in records if row["kind"] == "step"]
    assert len(steps) == 8 and all(row["status"] == "succeeded" for row in steps)
    assert not any(row["reused"] for row in steps)
    assert any(row["kind"] == "audit" for row in records)


async def test_changed_constraints_reuse_persisted_search_details_not_comparison(
    repository, dag_settings, shopping_request
):
    first = await execute(repository, dag_settings, shopping_request)
    old_evidence = repository.evidence(first["id"])
    reopened = Repository(dag_settings.database_url)
    try:
        second = await execute(
            reopened,
            dag_settings,
            shopping_request.model_copy(update={"minimum_ram_gb": 32}),
            session_id=first["session_id"],
            revision=1,
            key="new-ram-revision",
        )
        assert second["status"] == "partial", second["error"]
        assert second["tool_calls"] == 0
        assert second["report"]["recommended_ids"] == ["demo-pine-32"]
        steps = [
            row["payload"] for row in reopened.execution(second["id"]) if row["kind"] == "step"
        ]
        assert sum(row["reused"] for row in steps) == 7
        assert next(row for row in steps if row["step_id"] == "compare")["reused"] is False
        old_dates = {row["facts"]["candidate_id"]: row["collected_at"] for row in old_evidence}
        for row in reopened.evidence(second["id"]):
            assert row["run_id"] == second["id"]
            assert row["collected_at"] == old_dates[row["facts"]["candidate_id"]]
            assert set(row["facts"]["field_sources"].values()) == {row["evidence_id"]}
    finally:
        reopened.engine.dispose()


async def test_changed_source_filters_invalidate_upstream_and_descendants(
    repository, dag_settings, shopping_request
):
    first = await execute(repository, dag_settings, shopping_request)
    second = await execute(
        repository,
        dag_settings,
        shopping_request.model_copy(update={"condition": "any"}),
        session_id=first["session_id"],
        revision=1,
        key="change-condition",
    )
    assert second["tool_calls"] == 7
    assert not any(
        row["payload"]["reused"]
        for row in repository.execution(second["id"])
        if row["kind"] == "step"
    )


async def test_partial_failure_still_compares_successful_candidates_and_reports_gaps(
    repository, dag_settings, shopping_request
):
    settings = dag_settings.model_copy(update={"demo_scenario": "partial"})
    run = await execute(repository, settings, shopping_request)
    assert run["status"] == "partial", run["error"]
    assert len(repository.evidence(run["id"])) == 5
    outcomes = [row["payload"] for row in repository.execution(run["id"]) if row["kind"] == "step"]
    assert any(row["status"] == "failed" for row in outcomes)
    assert next(row for row in outcomes if row["step_id"] == "compare")["status"] == "succeeded"
    assert not any(row["status"] == "dependency_failed" for row in outcomes)
    report = run["report"]
    assert len(report["comparisons"]) == 5
    assert report["recommended_ids"] == ["demo-aurora-16"]
    coverage = {entry["item_id"]: entry for entry in report["coverage"]}
    assert len(coverage) == 6
    assert coverage["demo-pine-32"] == {
        "item_id": "demo-pine-32",
        "status": "missing",
        "candidate_ids": [],
    }
    assert coverage["demo-aurora-16"]["status"] == "compared"
    assert coverage["demo-aurora-16"]["candidate_ids"] == ["demo-aurora-16"]
    assert any(
        "1 searched candidate(s) have no verified evidence" in line
        for line in report["limitations"]
    )


async def test_detail_steps_are_bounded_and_concurrent(
    repository, dag_settings, shopping_request, monkeypatch
):
    active = 0
    peak = 0
    original = DemoAdapter.details

    async def measured(adapter, identifier):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.025)
        try:
            return await original(adapter, identifier)
        finally:
            active -= 1

    monkeypatch.setattr(DemoAdapter, "details", measured)
    run = await execute(repository, dag_settings, shopping_request)
    assert run["report"] and 1 < peak <= 3


async def test_live_path_plans_reviews_and_audits_with_offline_responses(
    repository, dag_settings, shopping_request, monkeypatch
):
    calls = mock_model(monkeypatch, repository, shopping_request)
    run = await execute(repository, live_settings(dag_settings), shopping_request)
    assert run["status"] == "partial", run["error"]
    assert calls == ["PlanProposal", "ReviewDecision", "AnswerAudit"]
    assert run["model_calls"] == 3
    assert (
        next(row for row in repository.execution(run["id"]) if row["kind"] == "plan")["payload"][
            "origin"
        ]
        == "model"
    )
    assert run["report"]["recommended_ids"]


async def test_invalid_plan_is_labeled_template_not_fake_model_success(
    repository, dag_settings, shopping_request, monkeypatch
):
    mock_model(monkeypatch, repository, shopping_request, invalid_plan=True)
    run = await execute(repository, live_settings(dag_settings), shopping_request)
    assert run["report"], run["error"]
    assert (
        next(row for row in repository.execution(run["id"]) if row["kind"] == "plan")["payload"][
            "origin"
        ]
        == "template"
    )
    assert any("not successful model planning" in note for note in run["report"]["limitations"])


async def test_replanning_reuses_but_stops_when_no_progress(
    repository, dag_settings, shopping_request, monkeypatch
):
    calls = mock_model(monkeypatch, repository, shopping_request, review_action="replan")
    run = await execute(repository, live_settings(dag_settings), shopping_request)
    assert run["report"], run["error"]
    assert run["tool_calls"] == 7 and run["model_calls"] <= 4
    assert calls.count("PlanProposal") == 2
    assert run["report"]["recommended_ids"] == []
    records = repository.execution(run["id"])
    assert (
        next(row for row in records if row["kind"] == "stop")["payload"]["reason"] == "no_progress"
    )
    assert sum(row["payload"]["reused"] for row in records if row["kind"] == "step") == 7


async def test_local_replanning_retries_only_failed_detail(
    repository, dag_settings, shopping_request, monkeypatch
):
    original = DemoAdapter.details
    detail_attempts = {}
    model_calls = []

    async def transient(adapter, identifier):
        detail_attempts[identifier] = detail_attempts.get(identifier, 0) + 1
        if identifier == "demo-pine-32" and detail_attempts[identifier] <= 2:
            raise SourceError("unavailable", "offline temporary failure")
        return await original(adapter, identifier)

    async def respond(_settings, schema, _prompt, observation):
        model_calls.append(schema)
        if schema is PlanProposal:
            value = PlanProposal.model_validate(template_plan("laptop").model_dump())
        else:
            assert schema is ReviewDecision
            finish = model_calls.count(ReviewDecision) == 2
            items = [
                item
                for item in observation["evidence"]["items"]
                if item["comparison"]["status"] == "passed"
            ][:3]
            value = ReviewDecision(
                decision="finish" if finish else "replan",
                reason="补查失败的详情步骤",
                recommended_ids=[item["candidate_id"] for item in items] if finish else [],
                evidence_ids=[item["evidence_id"] for item in items] if finish else [],
                questions=[],
            )
        return value, {"duration_ms": 1, "total_tokens": 10, "cost": None}

    monkeypatch.setattr(DemoAdapter, "details", transient)
    monkeypatch.setattr(dag_agent, "request_structured", respond)
    run = await execute(repository, live_settings(dag_settings), shopping_request)
    assert run["report"], run["error"]
    assert run["tool_calls"] == 9 and run["model_calls"] == 4
    assert detail_attempts["demo-pine-32"] == 3
    assert all(
        count == 1 for identifier, count in detail_attempts.items() if identifier != "demo-pine-32"
    )
    assert len(run["report"]["comparisons"]) == 6
    second = [
        row["payload"]
        for row in repository.execution(run["id"])
        if row["kind"] == "step" and row["payload"]["round"] == 1
    ]
    assert sum(row["reused"] for row in second) == 6


async def test_answer_audit_rejection_never_publishes(
    repository, dag_settings, shopping_request, monkeypatch
):
    mock_model(monkeypatch, repository, shopping_request, audit_verdict="invalid")
    run = await execute(repository, live_settings(dag_settings), shopping_request)
    assert run["status"] == "failed" and run["report"] is None
    assert run["error"]["code"] == "answer_rejected"
    assert len(repository.evidence(run["id"])) == 6


@pytest.mark.parametrize(
    "limits,reason",
    [
        ({"max_model_calls": 3}, "model_budget_exhausted"),
        ({"max_reviews": 1}, "review_limit"),
        ({"max_replans": 0}, "replan_limit"),
    ],
)
async def test_replanning_requires_budget_for_both_plan_and_review(
    repository, dag_settings, shopping_request, monkeypatch, limits, reason
):
    calls = mock_model(monkeypatch, repository, shopping_request, review_action="replan")
    settings = live_settings(dag_settings).model_copy(update=limits)
    run = await execute(repository, settings, shopping_request)
    assert run["report"], run["error"]
    assert calls == ["PlanProposal", "ReviewDecision"]
    records = repository.execution(run["id"])
    stopped = next(row["payload"] for row in records if row["kind"] == "stop")
    assert stopped["reason"] == reason


async def test_audit_budget_uses_explicit_deterministic_fallback(
    repository, dag_settings, shopping_request, monkeypatch
):
    calls = mock_model(monkeypatch, repository, shopping_request)
    settings = live_settings(dag_settings).model_copy(update={"max_model_calls": 2})
    run = await execute(repository, settings, shopping_request)
    assert run["report"] and run["model_calls"] == 2
    assert calls == ["PlanProposal", "ReviewDecision"]
    audit = next(row for row in repository.execution(run["id"]) if row["kind"] == "audit")[
        "payload"
    ]
    assert audit["method"] == "rules_fallback" and audit["reason"] == "model_budget_exhausted"


async def test_authorization_failure_pauses_without_retrying_or_publishing(
    repository, dag_settings, shopping_request, monkeypatch
):
    async def unauthorized(_adapter, _identifier):
        raise SourceError("authorization_denied", "offline authorization failure")

    monkeypatch.setattr(DemoAdapter, "details", unauthorized)
    run = await execute(repository, dag_settings, shopping_request)
    assert run["status"] == "waiting_for_input", run["error"]
    assert run["report"] is None and run["error"]["code"] == "user_action_required"
    assert run["tool_calls"] <= 7
    assert repository.claim() is None


async def test_review_clarification_pauses_with_questions(
    repository, dag_settings, shopping_request, monkeypatch
):
    mock_model(monkeypatch, repository, shopping_request, review_action="clarify")
    run = await execute(repository, live_settings(dag_settings), shopping_request)
    assert run["status"] == "waiting_for_input" and run["model_calls"] == 2
    assert "用途" in run["error"]["message"]


async def test_parallel_budget_never_exceeds_limit(repository, dag_settings, shopping_request):
    settings = dag_settings.model_copy(update={"max_tool_calls": 2})
    run = await execute(repository, settings, shopping_request)
    assert run["tool_calls"] == 2
    assert run["status"] in {"partial", "failed"}


async def test_execution_api_scoped_and_cascades_with_session_deletion(
    repository, dag_settings, shopping_request
):
    run = await execute(repository, dag_settings, shopping_request)
    with TestClient(create_app(dag_settings, repository)) as client:
        response = client.get(f"/api/v1/runs/{run['id']}/execution")
        assert response.status_code == 200 and response.json()["records"]
        assert client.get(f"/api/v1/runs/{run['id']}/plan").json()["kind"] == "dag"
    other = Repository(dag_settings.database_url, owner_id="another-user")
    try:
        with pytest.raises(NotFound):
            other.execution(run["id"])
    finally:
        other.engine.dispose()
    repository.delete_session(run["session_id"])
    with pytest.raises(NotFound):
        repository.execution(run["id"])


def test_strict_model_schemas_have_closed_objects_and_all_properties_required():
    for contract in (PlanProposal, ReviewDecision, AnswerAudit):
        schema = contract.model_json_schema(by_alias=True)
        pending = [schema]
        while pending:
            node = pending.pop()
            if isinstance(node, dict):
                if node.get("type") == "object":
                    assert node.get("additionalProperties") is False
                    assert set(node.get("required", [])) == set(node.get("properties", {}))
                pending.extend(node.values())
            elif isinstance(node, list):
                pending.extend(node)
        assert "offline-key" not in json.dumps(schema)
