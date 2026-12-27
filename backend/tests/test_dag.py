import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from worthpilot.adapters import SourceError
from worthpilot.dag import (
    MAX_JSON_BYTES,
    DagExecutor,
    ExecutionScope,
    Plan,
    PlanStep,
    PlanValidationError,
    Ref,
    StepResult,
    ToolSpec,
    validate_plan,
)
from worthpilot.persistence import BudgetExceeded, Stopped


class SearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=100)


class DetailsArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_ids: list[str] = Field(min_length=1, max_length=6)


class CompareArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_ids: list[str]


@pytest.fixture
def scope():
    return ExecutionScope(
        owner_id="owner",
        session_id="session",
        market="US",
        currency="USD",
        data_mode="demo",
        source="catalog",
        authorization_scope="read:catalog",
    )


def reference(step_id="search", path=None):
    return {"$ref": {"step_id": step_id, "path": ["item_ids"] if path is None else path}}


def chain(query="laptop"):
    return Plan(
        steps=[
            PlanStep(
                step_id="search", tool_name="search", arguments={"query": query}, goal="Search"
            ),
            PlanStep(
                step_id="details",
                tool_name="details",
                arguments={"item_ids": reference()},
                depends_on=["search"],
                goal="Read details",
            ),
            PlanStep(
                step_id="compare",
                tool_name="compare",
                arguments={"evidence_ids": reference("details", ["evidence_ids"])},
                depends_on=["details"],
                goal="Compare evidence",
            ),
        ]
    )


def tools(calls):
    async def search(arguments):
        assert isinstance(arguments, SearchArguments)
        calls.append(("search", arguments.query))
        return {"item_ids": ["item-a", "item-b"], "metadata": {"weights": [3, 4]}}

    async def details(arguments):
        assert isinstance(arguments, DetailsArguments)
        calls.append(("details", tuple(arguments.item_ids)))
        return {"evidence_ids": [f"evidence:{item}" for item in arguments.item_ids]}

    async def compare(arguments):
        assert isinstance(arguments, CompareArguments)
        calls.append(("compare", tuple(arguments.evidence_ids)))
        return {"count": len(arguments.evidence_ids)}

    return {
        "search": ToolSpec(SearchArguments, search, "search-v1"),
        "details": ToolSpec(DetailsArguments, details, "details-v1"),
        "compare": ToolSpec(CompareArguments, compare, "compare-v1"),
    }


async def test_executes_and_persists_reuses_without_extending_ttl(scope):
    calls = []
    events = []
    published = []
    checked = []

    async def event(kind, payload):
        events.append((kind, payload))

    async def on_result(result):
        published.append(result)

    async def before_step(step):
        checked.append(step.step_id)

    executor = DagExecutor(
        tools(calls), scope, event=event, on_result=on_result, before_step=before_step
    )
    first = await executor.execute(chain())
    assert [entry[0] for entry in calls] == ["search", "details", "compare"]
    assert all(result.status == "succeeded" and not result.reused for result in first.values())
    persisted = json.dumps(
        {identifier: result.model_dump(mode="json") for identifier, result in first.items()}
    )
    restored = {
        identifier: StepResult.model_validate(document)
        for identifier, document in json.loads(persisted).items()
    }
    second = await executor.execute(chain(), restored)
    assert len(calls) == 3
    assert all(result.reused and result.reason == "cache_hit" for result in second.values())
    assert all(
        second[identifier].expires_at == first[identifier].expires_at for identifier in first
    )
    assert len(published) == 6 and checked == list(first) * 2
    assert len([kind for kind, payload in events if kind == "step_reused"]) == 3
    assert all(result.expires_at.tzinfo is UTC for result in second.values())
    assert first["compare"].expires_at <= first["details"].expires_at <= first["search"].expires_at


async def test_on_result_hydrates_reused_search_before_details(scope):
    authorized = set()
    calls = []
    specs = tools(calls)
    original = specs["details"].handler

    async def details(arguments):
        assert authorized.issuperset(arguments.item_ids)
        return await original(arguments)

    async def publish(result):
        if result.step_id == "search":
            await asyncio.sleep(0)
            authorized.update(result.output["item_ids"])
            result.output["item_ids"].clear()

    specs["details"] = replace(specs["details"], handler=details, reusable=False)
    first = await DagExecutor(specs, scope, on_result=publish).execute(chain())
    authorized.clear()
    second = await DagExecutor(specs, scope, on_result=publish).execute(chain(), first)
    assert second["search"].reused
    assert second["search"].output["item_ids"] == ["item-a", "item-b"]
    assert not second["details"].reused and second["details"].reason == "not_reusable"
    assert second["compare"].reason == "upstream_refreshed"


@pytest.mark.parametrize(
    "field",
    [
        "owner_id",
        "session_id",
        "market",
        "currency",
        "data_mode",
        "source",
        "authorization_scope",
        "context_fingerprint",
    ],
)
async def test_every_scope_field_invalidates(scope, field):
    calls = []
    specs = tools(calls)
    first = await DagExecutor(specs, scope).execute(chain())
    changed = scope.model_copy(update={field: "changed"})
    second = await DagExecutor(specs, changed).execute(chain(), first)
    assert not any(result.reused for result in second.values())
    assert second["search"].reason == "scope_changed"
    assert second["details"].reason == "upstream_refreshed"
    with pytest.raises(ValidationError):
        scope.market = "other"


@pytest.mark.parametrize("change", ["arguments", "goal", "tool", "version", "ttl", "expiry"])
async def test_upstream_changes_invalidate_descendants_despite_identical_output(scope, change):
    calls = []
    specs = tools(calls)
    plan = chain()
    first = await DagExecutor(specs, scope).execute(plan)
    expected_reason = "plan_or_arguments_changed"
    if change == "arguments":
        plan.steps[0].arguments["query"] = "desktop"
    elif change == "goal":
        plan.steps[0].goal = "Revised goal"
    elif change == "tool":
        specs["alternate"] = specs["search"]
        plan.steps[0].tool_name = "alternate"
        expected_reason = "tool_changed"
    elif change == "version":
        specs["search"] = replace(specs["search"], version="search-v2")
        expected_reason = "tool_version_changed"
    elif change == "ttl":
        specs["search"] = replace(specs["search"], ttl=60)
    elif change == "expiry":
        first["search"] = first["search"].model_copy(
            update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)}
        )
        expected_reason = "expired"
    second = await DagExecutor(specs, scope).execute(plan, first)
    assert all(second[identifier].output == first[identifier].output for identifier in first)
    assert not any(result.reused for result in second.values())
    assert second["search"].reason == expected_reason
    assert second["details"].reason == second["compare"].reason == "upstream_refreshed"
    if change != "expiry":
        assert all(
            second[identifier].fingerprint != first[identifier].fingerprint for identifier in first
        )


async def test_local_replanning_reuses_unaffected_branch_and_runs_added_steps(scope):
    calls = []
    specs = tools(calls)
    plan = chain()
    plan.steps.append(PlanStep(step_id="other", tool_name="search", arguments={"query": "phone"}))
    first = await DagExecutor(specs, scope).execute(plan)
    plan.steps[0].arguments["query"] = "desktop"
    plan.steps.append(PlanStep(step_id="new", tool_name="search", arguments={"query": "tablet"}))
    second = await DagExecutor(specs, scope).execute(plan, first)
    assert second["other"].reused
    assert second["new"].reason == "cache_missing"
    assert not second["search"].reused and not second["compare"].reused


async def test_dependency_definition_and_ref_path_changes_invalidate(scope):
    calls = []
    specs = tools(calls)
    plan = chain()
    plan.steps.append(PlanStep(step_id="other", tool_name="search", arguments={"query": "phone"}))
    first = await DagExecutor(specs, scope).execute(plan)
    plan.steps[1].depends_on.append("other")
    second = await DagExecutor(specs, scope).execute(plan, first)
    assert second["search"].reused and second["other"].reused
    assert second["details"].reason == "dependency_changed"
    plan.steps[1].arguments["item_ids"] = reference("other")
    third = await DagExecutor(specs, scope).execute(plan, second)
    assert third["details"].reason == "plan_or_arguments_changed"
    assert third["compare"].reason == "upstream_refreshed"


async def test_nonreusable_compare_and_live_policy(scope):
    calls = []
    specs = tools(calls)
    specs["compare"] = replace(specs["compare"], reusable=False)
    first = await DagExecutor(specs, scope).execute(chain())
    second = await DagExecutor(specs, scope).execute(chain(), first)
    assert second["search"].reused and second["details"].reused
    assert second["compare"].reason == "not_reusable"
    live_specs = {name: replace(spec, reusable=False) for name, spec in specs.items()}
    live_scope = scope.model_copy(update={"data_mode": "live"})
    live_first = await DagExecutor(live_specs, live_scope).execute(chain())
    live_second = await DagExecutor(live_specs, live_scope).execute(chain(), live_first)
    assert not any(result.reused for result in live_second.values())


async def test_tampered_output_and_mismatched_previous_identity_are_not_reused(scope):
    calls = []
    specs = tools(calls)
    first = await DagExecutor(specs, scope).execute(chain())
    first["search"].output["item_ids"] = ["forged"]
    second = await DagExecutor(specs, scope).execute(chain(), first)
    assert second["search"].reason == "plan_or_arguments_changed"
    second["search"] = second["search"].model_copy(update={"step_id": "other"})
    third = await DagExecutor(specs, scope).execute(chain(), second)
    assert third["search"].reason == "tool_changed"


@pytest.mark.parametrize("concurrency", [1, 2, 3])
async def test_concurrency_bound_and_real_overlap(scope, concurrency):
    active = 0
    peak = 0
    entered = asyncio.Event()
    release = asyncio.Event()

    async def handler(arguments):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        if active == concurrency:
            entered.set()
        await release.wait()
        active -= 1
        return {"query": arguments.query}

    plan = Plan(
        steps=[
            PlanStep(step_id=f"step-{index}", tool_name="search", arguments={"query": str(index)})
            for index in range(8)
        ]
    )
    executor = DagExecutor(
        {"search": ToolSpec(SearchArguments, handler, "1")}, scope, concurrency=concurrency
    )
    task = asyncio.create_task(executor.execute(plan))
    await asyncio.wait_for(entered.wait(), 2)
    assert peak == concurrency
    release.set()
    results = await asyncio.wait_for(task, 2)
    assert peak == concurrency and active == 0 and len(results) == 8


async def test_layer_barrier_and_parent_result_publication(scope):
    started = asyncio.Event()
    release = asyncio.Event()
    published = set()
    calls = []
    specs = tools(calls)

    async def slow(arguments):
        started.set()
        await release.wait()
        return {"item_ids": ["slow"]}

    async def details(arguments):
        assert published == {"search", "slow"}
        return {"evidence_ids": arguments.item_ids}

    async def publish(result):
        published.add(result.step_id)

    specs["slow"] = ToolSpec(SearchArguments, slow, "1")
    specs["details"] = replace(specs["details"], handler=details)
    plan = chain()
    plan.steps.append(PlanStep(step_id="slow", tool_name="slow", arguments={"query": "slow"}))
    task = asyncio.create_task(DagExecutor(specs, scope, on_result=publish).execute(plan))
    await asyncio.wait_for(started.wait(), 2)
    assert "details" not in published
    release.set()
    await asyncio.wait_for(task, 2)


@pytest.mark.parametrize(
    "bad",
    [
        {"$ref": {"step_id": "search", "path": ["item_ids"], "secret": "no"}},
        {"$ref": {"step_id": "search", "path": ["item_ids"]}, "other": 1},
        {"$ref": {"step_id": "search", "path": "item_ids"}},
        {"$ref": {"step_id": "search", "path": [-1]}},
        {"$ref": {"step_id": "search", "path": [True]}},
        {"$ref": {"step_id": "search", "path": [65536]}},
        {"$ref": {"step_id": "search", "path": ["__class__"]}},
        {"$ref": {"step_id": "search", "path": [""]}},
        {"$ref": {"step_id": "search", "path": ["x" * 257]}},
        {"$ref": {"step_id": "search", "path": ["key"] * 17}},
        {"$ref": {"step_id": "missing", "path": []}},
        {"$ref": {"step_id": "details", "path": []}},
    ],
)
async def test_ref_denial_happens_before_any_tool(scope, bad):
    calls = []
    plan = chain()
    plan.steps[1].arguments["item_ids"] = bad
    with pytest.raises(PlanValidationError):
        await DagExecutor(tools(calls), scope).execute(plan)
    assert calls == []


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "missing",
        "cycle",
        "self",
        "whitelist",
        "write",
        "repeated_dependency",
        "nonancestor",
    ],
)
async def test_invalid_graphs_are_atomic(scope, change):
    calls = []
    specs = tools(calls)
    plan = chain()
    if change == "duplicate":
        plan.steps[1].step_id = "search"
    elif change == "missing":
        plan.steps[1].depends_on = ["absent"]
    elif change == "cycle":
        plan.steps[0].depends_on = ["compare"]
    elif change == "self":
        plan.steps[0].depends_on = ["search"]
    elif change == "whitelist":
        plan.steps[1].tool_name = "unapproved"
    elif change == "write":
        specs["details"] = replace(specs["details"], read_only=False)
    elif change == "repeated_dependency":
        plan.steps[1].depends_on = ["search", "search"]
    elif change == "nonancestor":
        plan.steps[1].depends_on = []
    with pytest.raises(PlanValidationError):
        await DagExecutor(specs, scope).execute(plan)
    assert calls == []


def test_step_count_and_whole_plan_schema_are_bounded():
    with pytest.raises(ValidationError):
        Plan(steps=[])
    with pytest.raises(ValidationError):
        Plan(steps=[chain().steps[0]] * 13)
    with pytest.raises(ValidationError):
        Plan.model_validate({"steps": chain().model_dump()["steps"], "concurrency": 100})
    with pytest.raises(ValidationError):
        PlanStep(step_id="bad id", tool_name="search", arguments={})
    assert Ref.model_validate(reference()).model_dump(by_alias=True) == reference()


class NestedArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Literal["fixed"]
    values: list[int] = Field(max_length=2)


class MixedArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nested: NestedArguments
    count: int = Field(ge=1, le=4)
    name: str = Field(min_length=2, pattern="^[a-z]+$")


@pytest.mark.parametrize(
    "change", ["type", "missing", "extra", "nested", "bound", "list_bound", "pattern", "extra_ref"]
)
async def test_static_schema_fields_still_checked_with_refs(scope, change):
    calls = []
    specs = tools(calls)
    specs["mixed"] = ToolSpec(MixedArguments, specs["search"].handler, "1")
    arguments = {
        "nested": {"label": "fixed", "values": [reference("search", ["metadata", "weights", 0])]},
        "count": 2,
        "name": "valid",
    }
    if change == "type":
        arguments["count"] = "wrong"
    elif change == "missing":
        del arguments["count"]
    elif change == "extra":
        arguments["surprise"] = True
    elif change == "nested":
        arguments["nested"]["label"] = "wrong"
    elif change == "bound":
        arguments["count"] = 10
    elif change == "list_bound":
        arguments["nested"]["values"] *= 3
    elif change == "pattern":
        arguments["name"] = "123"
    elif change == "extra_ref":
        arguments["surprise"] = reference()
    plan = Plan(
        steps=[
            chain().steps[0],
            PlanStep(
                step_id="mixed", tool_name="mixed", arguments=arguments, depends_on=["search"]
            ),
        ]
    )
    with pytest.raises(PlanValidationError):
        await DagExecutor(specs, scope).execute(plan)
    assert calls == []


async def test_nested_refs_dict_list_paths_and_transitive_ancestor(scope):
    calls = []
    specs = tools(calls)

    async def mixed(arguments):
        assert arguments.nested.values == [3, 4]
        return {"ok": True}

    specs["mixed"] = ToolSpec(MixedArguments, mixed, "1")
    plan = chain()
    plan.steps[2] = PlanStep(
        step_id="mixed",
        tool_name="mixed",
        depends_on=["details"],
        arguments={
            "nested": {
                "label": "fixed",
                "values": [
                    reference("search", ["metadata", "weights", 0]),
                    reference("search", ["metadata", "weights", 1]),
                ],
            },
            "count": 2,
            "name": "valid",
        },
    )
    assert validate_plan(plan, specs) == [["search"], ["details"], ["mixed"]]
    result = await DagExecutor(specs, scope).execute(plan)
    assert result["mixed"].status == "succeeded"


@pytest.mark.parametrize(
    "path",
    [
        ["missing"],
        ["item_ids", 10],
        ["item_ids", "0"],
        ["metadata", 0],
        ["item_ids", 0, "upper"],
        ["metadata.weights"],
    ],
)
async def test_ref_resolution_never_uses_attributes_or_coerces_paths(scope, path):
    calls = []
    plan = chain()
    plan.steps[1].arguments["item_ids"] = reference(path=path)
    result = await DagExecutor(tools(calls), scope).execute(plan)
    assert result["details"].status == "failed"
    assert result["details"].error["code"] == "invalid_reference"
    assert result["compare"].status == "dependency_failed"
    assert len(calls) == 1


async def test_resolved_arguments_revalidated_before_handler(scope):
    calls = []
    specs = tools(calls)

    async def search(arguments):
        return {"item_ids": [1, 2]}

    specs["search"] = replace(specs["search"], handler=search)
    results = await DagExecutor(specs, scope).execute(chain())
    assert results["details"].error["code"] == "invalid_arguments"
    assert results["compare"].status == "dependency_failed"
    assert calls == []


class CrossValidatedArguments(BaseModel):
    item_ids: list[str]
    limit: int

    @model_validator(mode="after")
    def valid_count(self):
        if len(self.item_ids) > self.limit:
            raise ValueError("secret must not leak")
        return self


async def test_custom_validators_deferred_until_resolution_and_redacted(scope):
    calls = []
    specs = tools(calls)
    specs["details"] = replace(specs["details"], argument_model=CrossValidatedArguments)
    plan = chain()
    plan.steps[1].arguments["limit"] = 1
    results = await DagExecutor(specs, scope).execute(plan)
    assert results["details"].error["code"] == "invalid_arguments"
    assert "secret" not in results["details"].model_dump_json()


@pytest.mark.parametrize(
    "error,status,code",
    [
        (SourceError("authentication_missing", "secret"), "blocked", "authentication_missing"),
        (SourceError("authorization_denied", "secret"), "blocked", "authorization_denied"),
        (SourceError("login_required", "secret"), "blocked", "login_required"),
        (SourceError("rate_limited", "secret"), "failed", "rate_limited"),
        (SourceError("timeout", "secret"), "failed", "timeout"),
        (SourceError("unknown-secret-code", "secret"), "failed", "source_error"),
        (RuntimeError("private credential"), "failed", "tool_failed"),
    ],
)
async def test_failures_are_isolated_redacted_and_not_retried(scope, error, status, code):
    calls = []
    attempts = 0
    specs = tools(calls)

    async def fail(arguments):
        nonlocal attempts
        attempts += 1
        raise error

    specs["bad"] = ToolSpec(SearchArguments, fail, "1")
    plan = chain()
    plan.steps[0].tool_name = "bad"
    plan.steps.append(PlanStep(step_id="good", tool_name="search", arguments={"query": "good"}))
    results = await DagExecutor(specs, scope).execute(plan)
    assert results["search"].status == status and results["search"].error["code"] == code
    assert results["details"].status == results["compare"].status == "dependency_failed"
    assert results["good"].status == "succeeded" and attempts == 1
    assert "secret" not in results["search"].model_dump_json()
    assert "private credential" not in results["search"].model_dump_json()
    again = await DagExecutor(specs, scope).execute(plan, results)
    assert again["search"].reason == "previous_failed" and attempts == 2
    assert again["good"].reused


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("deadline"),
        BudgetExceeded(),
        Stopped(),
        asyncio.CancelledError(),
        SourceError("budget_exhausted", "stop"),
        SourceError("cancelled", "stop"),
    ],
)
async def test_control_exceptions_propagate_and_cancel_siblings(scope, error):
    entered = asyncio.Event()
    cleaned = asyncio.Event()

    async def handler(arguments):
        if arguments.query == "failure":
            await entered.wait()
            raise error
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    specs = {"search": ToolSpec(SearchArguments, handler, "1")}
    plan = Plan(
        steps=[
            PlanStep(step_id=name, tool_name="search", arguments={"query": name})
            for name in ("failure", "sibling")
        ]
    )
    with pytest.raises(type(error)) as caught:
        await DagExecutor(specs, scope).execute(plan)
    assert caught.value is error
    assert cleaned.is_set()


async def test_external_deadline_propagates_timeout_and_cleans_tasks(scope):
    entered = asyncio.Event()
    cleaned = asyncio.Event()

    async def handler(arguments):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    async def run():
        async with asyncio.timeout(0.02):
            await DagExecutor({"search": ToolSpec(SearchArguments, handler, "1")}, scope).execute(
                Plan(steps=[chain().steps[0]])
            )

    with pytest.raises(TimeoutError):
        await run()
    assert entered.is_set() and cleaned.is_set()


@pytest.mark.parametrize("callback", ["before_step", "on_result", "event"])
async def test_callback_failures_propagate(scope, callback):
    async def fail(*arguments):
        raise BudgetExceeded("stop")

    with pytest.raises(BudgetExceeded):
        await DagExecutor(tools([]), scope, **{callback: fail}).execute(chain())


def too_deep():
    value = {}
    for _ in range(18):
        value = {"child": value}
    return value


@pytest.mark.parametrize(
    "output",
    [
        {"value": "x" * MAX_JSON_BYTES},
        {"value": "界" * (MAX_JSON_BYTES // 2)},
        {"value": [0] * 8200},
        {"value": float("nan")},
        {"value": float("inf")},
        {"value": {"set"}},
        {"value": datetime.now(UTC)},
        {1: "bad"},
        {"value": object()},
        too_deep(),
        ["not-an-object"],
        {"value": "\ud800"},
    ],
)
async def test_output_limits_and_json_only(scope, output):
    async def handler(arguments):
        return output

    result = await DagExecutor({"search": ToolSpec(SearchArguments, handler, "1")}, scope).execute(
        Plan(steps=[chain().steps[0]])
    )
    assert result["search"].status == "failed"
    assert result["search"].error["code"] == "invalid_output"
    assert result["search"].output is None


@pytest.mark.parametrize(
    "arguments",
    [
        too_deep(),
        {"value": "x" * MAX_JSON_BYTES},
        {"value": object()},
        {1: "wrong"},
        {"value": (1, 2)},
    ],
)
def test_argument_json_bounds(arguments):
    with pytest.raises(ValidationError):
        PlanStep(step_id="step", tool_name="search", arguments=arguments)


@pytest.mark.parametrize("concurrency", [0, 4, -1, True, 1.5])
def test_invalid_concurrency(scope, concurrency):
    with pytest.raises(ValueError):
        DagExecutor(tools([]), scope, concurrency=concurrency)


@pytest.mark.parametrize("ttl", [-1, float("inf"), float("nan"), True, "900", 32_000_000])
def test_invalid_ttl(ttl):
    with pytest.raises(ValueError):
        replace(tools([])["search"], ttl=ttl)


async def test_zero_ttl_never_reuses_and_aware_persistence_is_required(scope):
    calls = []
    specs = tools(calls)
    specs["search"] = replace(specs["search"], ttl=0)
    first = await DagExecutor(specs, scope).execute(chain())
    second = await DagExecutor(specs, scope).execute(chain(), first)
    assert not any(result.reused for result in second.values())
    document = first["search"].model_dump(mode="json")
    document["expires_at"] = "2026-01-01T00:00:00"
    with pytest.raises(ValidationError):
        StepResult.model_validate(document)
    document["expires_at"] = datetime.now(timezone(timedelta(hours=8)))
    assert StepResult.model_validate(document).expires_at.tzinfo is UTC


async def test_ref_reordering_of_dependencies_is_canonical(scope):
    calls = []
    specs = tools(calls)
    plan = chain()
    plan.steps.append(PlanStep(step_id="other", tool_name="search", arguments={"query": "other"}))
    plan.steps[1].depends_on.append("other")
    first = await DagExecutor(specs, scope).execute(plan)
    plan.steps[1].depends_on.reverse()
    plan.steps.reverse()
    second = await DagExecutor(specs, scope).execute(plan, first)
    assert all(result.reused for result in second.values())


async def test_result_json_roundtrip_and_invalid_status_combination(scope):
    result = (await DagExecutor(tools([]), scope).execute(chain()))["search"]
    assert StepResult.model_validate_json(result.model_dump_json()) == result
    document = result.model_dump(mode="json")
    document["status"] = "failed"
    with pytest.raises(ValidationError):
        StepResult.model_validate(document)


def ordering_chain():
    return Plan(
        steps=[
            PlanStep(step_id="search", tool_name="search", arguments={"query": "laptop"}),
            PlanStep(
                step_id="details",
                tool_name="details",
                arguments={"item_ids": reference()},
                depends_on=["search"],
            ),
            PlanStep(
                step_id="compare",
                tool_name="compare",
                arguments={"evidence_ids": reference("search", ["item_ids"])},
                depends_on=["search"],
                after=["details"],
            ),
        ]
    )


async def test_ordering_dependency_waits_but_does_not_propagate_failure(scope):
    calls = []
    specs = tools(calls)
    original = specs["details"].handler

    async def fail(arguments):
        calls.append(("details", tuple(arguments.item_ids)))
        raise SourceError("unavailable", "detail failed")

    specs["details"] = ToolSpec(DetailsArguments, fail, "details-v1")
    results = await DagExecutor(specs, scope).execute(ordering_chain())
    assert [entry[0] for entry in calls] == ["search", "details", "compare"]
    assert results["details"].status == "failed"
    assert results["compare"].status == "succeeded"
    assert results["compare"].output == {"count": 2}
    specs["details"] = ToolSpec(DetailsArguments, original, "details-v1")


def test_ordering_dependency_validation_and_layers():
    specs = tools([])
    layers = validate_plan(ordering_chain(), specs)
    assert layers == [["search"], ["details"], ["compare"]]
    cases = []
    ref_after = ordering_chain()
    ref_after.steps[2].arguments = {"evidence_ids": reference("details", ["evidence_ids"])}
    cases.append(ref_after)
    overlap = ordering_chain()
    overlap.steps[2].after = ["search"]
    cases.append(overlap)
    duplicate = ordering_chain()
    duplicate.steps[2].after = ["details", "details"]
    cases.append(duplicate)
    missing = ordering_chain()
    missing.steps[2].after = ["absent"]
    cases.append(missing)
    cycle = ordering_chain()
    cycle.steps[0].after = ["compare"]
    cases.append(cycle)
    for plan in cases:
        with pytest.raises(PlanValidationError):
            validate_plan(plan, specs)


async def test_ordering_dependency_change_invalidates_fingerprint(scope):
    calls = []
    specs = tools(calls)
    first = await DagExecutor(specs, scope).execute(ordering_chain())
    plan = ordering_chain()
    plan.steps[2].after = []
    second = await DagExecutor(specs, scope).execute(plan, first)
    assert second["compare"].reused is False
    assert second["search"].reused and second["details"].reused
