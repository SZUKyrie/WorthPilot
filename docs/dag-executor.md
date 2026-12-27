# Bounded dynamic DAG executor

`worthpilot.dag` executes a validated, runtime-supplied plan. It is not a planner,
model gateway, retry loop, evidence store, or budget authority. The parent harness
can revise a plan and call the executor again with persisted prior results;
unchanged eligible branches reuse results while affected descendants execute again.
No live or model requests are necessary to use or test this module.

## Integration API

```python
from worthpilot.dag import (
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

scope = ExecutionScope(
    owner_id="local-user",
    session_id="session-id",
    market="US",
    currency="USD",
    data_mode="demo",
    source="catalog",
    authorization_scope="catalog:read",
    context_fingerprint="request-context-v1",
)

specs = {
    "search": ToolSpec(
        argument_model=SearchArguments,
        handler=search,
        version="search-v1",
        reusable=True,
        read_only=True,
        ttl=900,
    ),
}

executor = DagExecutor(
    specs,
    scope,
    concurrency=3,
    before_step=ensure_active,
    on_result=persist_result,
    event=record_event,
)
results = await executor.execute(plan, previous=previous_results)
```

The example assumes application-defined argument models, handlers, callbacks, and
plan. Exact signatures:

- `Plan(steps: list[PlanStep])` has one to twelve steps.
- `PlanStep(step_id: str, tool_name: str, arguments: dict, depends_on: list[str] = [], goal: str = "")`.
- `ToolSpec(argument_model: type[BaseModel], handler: async (BaseModel) -> dict, version: str, reusable: bool = True, read_only: bool = True, ttl: float = 900)` is frozen. TTL is seconds, nonnegative, finite, at most one year. Use zero to prevent reuse.
- `ExecutionScope(owner_id, session_id, market, currency, data_mode, source, authorization_scope, context_fingerprint=None)` is frozen; every supplied field is a string except optional `context_fingerprint`.
- `DagExecutor(specs: Mapping[str, ToolSpec], scope: ExecutionScope, concurrency: int = 3, before_step=None, on_result=None, event=None)` rejects concurrency outside one to three.
- `await executor.execute(plan: Plan, previous: dict[str, StepResult] | None = None) -> dict[str, StepResult]` returns results keyed by step ID, ordered like the input plan.
- `validate_plan(plan: Plan, specs: Mapping[str, ToolSpec]) -> list[list[str]]` returns topological layers, or raises `PlanValidationError` (`ValueError`). Initial Pydantic construction can raise `ValidationError`.
- `await before_step(step: PlanStep) -> None` checks active execution/authorization only. It runs before every scheduled outcome, including reuse and dependency failure. The executor passes a copy; changing it cannot change the plan. **Do not reserve a tool attempt in this callback.**
- `await on_result(result: StepResult) -> None` receives a defensive copy of every terminal outcome, including reused results. It completes before the next layer starts. Callback mutation does not alter the canonical output or fingerprint.
- `await event(kind: str, payload: dict) -> None` receives `step_started`, `step_finished`, or `step_reused`. Payloads contain step/tool IDs and reason, plus terminal status, reuse flag, and fingerprint where applicable; never raw arguments, outputs, or exception messages.

Callbacks may execute concurrently for independent steps; parent persistence and
authorization-state updates must support that. Callback failures propagate without
being converted into tool errors. The parent owns transaction boundaries and any
recovery of partially persisted layers.

The parent should reserve shared budget inside each handler's existing tool wrapper,
which also owns retries and deadlines. Reuse bypasses that handler entirely. A
fresh handler receives its validated Pydantic argument instance, not an untyped dict.

## Plan and Ref validation

```json
{
  "steps": [
    {
      "step_id": "search",
      "tool_name": "search",
      "arguments": {"query": "laptop"},
      "depends_on": [],
      "goal": "Find candidates"
    },
    {
      "step_id": "details",
      "tool_name": "details",
      "arguments": {
        "item_ids": {"$ref": {"step_id": "search", "path": ["item_ids"]}}
      },
      "depends_on": ["search"],
      "goal": "Read authorized candidates"
    }
  ]
}
```

- IDs are unique, nonempty ASCII letters/digits/underscore/hyphen, at most 80 characters. Goals are at most 2,048 characters. Extra plan fields are forbidden: a plan cannot raise concurrency, TTL, or tool permissions.
- Every tool must be in the server registry and `read_only=True`. Missing, duplicate, cyclic, or self dependencies reject the entire plan before any handler runs.
- A Ref is exactly `{"$ref": {"step_id": "...", "path": [...]}}`. Additional envelope/target keys, omitted paths, bool indexes, floats, negative indexes, and attribute-like `__...` keys are rejected.
- Refs may occur in nested dicts/lists and target only declared transitive ancestors, never siblings or arbitrary saved results. An empty path selects the ancestor's complete output object.
- Paths have at most 16 segments. Keys are nonempty strings of at most 256 characters; list indexes are integers from zero to 65,535. String keys always index a dict; integers always index a list. Dots in a key are literal, not navigation. There is no `getattr`, expression evaluation, interpolation, or fallback-to-null.
- Arguments and outputs are bounded JSON only: at most 64 KiB of canonical UTF-8 JSON, maximum nesting depth 16 (root depth zero), and at most 8,192 JSON value nodes. Outputs must be dicts. Sets, tuples, non-string keys, objects, datetimes, nonfinite numbers, and invalid Unicode fail. The handler must normalize domain objects explicitly.
- Ref-free arguments use the tool's Pydantic validation. With unresolved Refs, a conservative partial JSON-schema walk checks static types, required/extra fields, local definitions, unions, nested containers, enums, constants, common length/count/numeric bounds, and patterns, treating valid Ref values as unresolved. Arbitrary Pydantic/custom validators and unsupported JSON-schema keywords are deferred, not advertised as statically checked.
- After resolution, **all** arguments undergo full Pydantic validation again before the handler. Tool models retain their own strictness/coercion policy; configure `strict=True` where required. Partial static checks intentionally reject obvious wrong JSON types even if Pydantic might later coerce them.

The executor takes a fresh plan snapshot at execution entry, so mutation of the
caller's plan cannot change an in-flight layer. Malformed refs and bad static
arguments reject the complete plan; missing result paths and runtime schema
mismatches become per-step failures.

## Scheduling and failures

Topological layers run in order. Steps within a layer run concurrently under a shared
executor semaphore, capped at three (also across overlapping calls on that executor).
All result callbacks in a layer finish before any step in the next layer starts.
This is deliberately a layer barrier rather than a fully eager ready queue.

Ordinary tool failures do not cancel independent siblings. Descendants of an
unsuccessful step receive `dependency_failed` and never call their handlers. Failed
and blocked steps have no output. No failures are automatically retried here.

Adapter `SourceError` authentication/authorization failures become `blocked`; known
other source codes become `failed`. Public messages are fixed and sanitized, never
copied from the exception. Unknown source codes map to `source_error`, and unexpected
ordinary exceptions map to `tool_failed`. Invalid tool outputs map to
`invalid_output`. Reference and argument failures use `invalid_reference` and
`invalid_arguments` respectively.

Raw `TimeoutError`, `BudgetExceeded`, `Stopped`, cancellation, and `SourceError`
budget/cancellation stop codes propagate to the parent. On a propagating exception,
the executor cancels and awaits remaining tasks in the layer before re-raising;
there are no orphaned sibling tasks. An adapter `SourceError("timeout", ...)` is a
normal terminal source failure after the parent's wrapper has exhausted its policy,
distinct from a raw harness deadline. Exceptions from persistence/events/active
checks also propagate. The parent must not translate these into implicit retries.

## Persistence and incremental reuse

`StepResult` is a Pydantic model with:

| Field | Meaning |
| --- | --- |
| `step_id`, `tool_name` | Current step identity |
| `status` | `succeeded`, `failed`, `dependency_failed`, or `blocked` |
| `output` | Bounded JSON dict for success; otherwise null |
| `error` | Sanitized error dict for failure; otherwise null |
| `fingerprint` | SHA-256 of canonical step definition, normalized resolved arguments, dependency fingerprints, scope fingerprint, tool version, TTL policy, status, output, and error |
| `dependency_fingerprints` | Direct dependency ID to fingerprint mapping |
| `scope_fingerprint` | SHA-256 over the complete execution scope |
| `tool_version` | Server-owned implementation version |
| `expires_at` | Required aware timestamp, normalized to UTC |
| `reused` | Whether this invocation reused a prior result |
| `reason` | Cache decision or pre-execution failure reason |

```python
documents = {step_id: result.model_dump(mode="json") for step_id, result in results.items()}
previous = {step_id: StepResult.model_validate(document) for step_id, document in documents.items()}
next_results = await executor.execute(revised_plan, previous=previous)
```

Persist these documents in the parent's authorized store; no process-local cache is
required. JSON-string roundtrips via `model_dump_json` / `model_validate_json` also
work. Hashes are not signatures: stored records still require owner/session
authorization, integrity, and retention controls.

Reuse requires success, a reusable read-only tool, an unexpired result, matching
scope/tool/version/dependency fingerprints, and an exact recomputed fingerprint.
Canonicalization ignores dict ordering and dependency-list ordering, but preserves
the raw argument/Ref structure, step ID, goal, normalized resolved values, output,
and TTL policy. Implementation changes require a new tool version. Changing a Ref
target/path or a goal invalidates reuse even when the resolved value is unchanged.

**Every direct dependency must itself have reused its prior result in this
invocation.** If upstream ran again because of expiry, nonreusability, changed
parameters, or any other reason, descendants run again even if the output and
fingerprint happen to be identical. This applies transitively. Unaffected branches
can still reuse results, and newly added steps execute normally. Removed steps are
not scheduled and cannot be referenced implicitly.

Expiry starts when a successful handler finishes, using its configured TTL, capped
at the earliest direct dependency expiry. Reuse never extends expiry. The executor
does not claim a cached price is a guaranteed transaction price, nor does it rewrite
timestamps within the output.

Terminal event/result reasons distinguish:

- `cache_hit`, `cache_missing`, `not_reusable`, `previous_failed`;
- `scope_changed`, `tool_changed`, `tool_version_changed`, `expired`;
- `dependency_changed`, `plan_or_arguments_changed`, `upstream_refreshed`;
- `dependency_failed`, `invalid_reference`, `invalid_arguments`.

For handler attempts, `reason` records the cache decision even when the handler
fails; inspect `status`/`error` for the execution failure. This distinguishes an
invalidated step from a downstream refresh without inventing savings statistics.

## Parent-specific responsibilities

- Set live tool reuse **off** unless `WP_ALLOW_LIVE_CACHE` and the relevant source-storage approvals explicitly permit it. Demo tools can be reusable. `ToolSpec.reusable` is the policy boundary; the generic executor does not read environment flags.
- Use `ttl=900` for the agreed integration default; use distinct tool TTLs where evidence policy requires them. Additional region/request state affecting results belongs in `context_fingerprint` or arguments. Avoid including unrelated revision counters that would prevent all useful cross-revision reuse.
- On a reused search result, hydrate the adapter's authorized candidate IDs in `on_result` before the next layer runs. The cached output remains unchanged.
- Copy reused detail evidence into the new run in `on_result`, retaining its original `collected_at` / `expires_at` and applying source-retention controls. Do not mutate cached output to point to newly generated rows; use parent-owned mapping/state for run-local identities.
- Keep the cross-revision compare tool nonreusable when it references new-run evidence or changed constraints. Reused detail callbacks must finish before comparison starts.
- Keep all external/tool/model attempts, retries, cancellation, deadlines, and local-replanning limits in the existing shared harness. The executor never initiates another model call or chooses a replacement plan.

## Offline validation

```sh
backend/.venv/bin/pytest backend/tests/test_dag.py -q
backend/.venv/bin/ruff check backend/src/worthpilot/dag.py backend/tests/test_dag.py
```

Tests cover bounded concurrent layers, graph/Ref denial, partial static schemas and
resolved custom validators, real ancestor resolution, persistence roundtrips,
scope/mode/source isolation, parameter/tool/version/dependency/TTL changes,
unchanged-output upstream refresh, independent branch reuse, result publication,
exception redaction, dependency failures, output limits, and propagated
deadline/budget/cancellation cleanup. All handlers are local test functions.
