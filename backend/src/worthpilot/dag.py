import asyncio
import hashlib
import json
import math
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from worthpilot.adapters import SourceError
from worthpilot.persistence import BudgetExceeded, Stopped

MAX_STEPS = 12
MAX_JSON_BYTES = 64 * 1024
MAX_JSON_DEPTH = 16
MAX_JSON_NODES = 8192
MAX_REF_PATH = 16

Identifier = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")]
Fingerprint = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class PlanValidationError(ValueError):
    pass


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _json_copy(value: Any) -> Any:
    nodes = 0
    size = 0

    def visit(current: Any, depth: int) -> None:
        nonlocal nodes, size
        nodes += 1
        size += 1
        if nodes > MAX_JSON_NODES or depth > MAX_JSON_DEPTH:
            raise ValueError("JSON exceeds structural limits")
        if type(current) is dict:
            if len(current) > MAX_JSON_NODES:
                raise ValueError("JSON exceeds structural limits")
            if any(type(key) is not str for key in current):
                raise ValueError("JSON object keys must be strings")
            for key, item in current.items():
                if len(key) > MAX_JSON_BYTES:
                    raise ValueError("JSON key exceeds size limit")
                size += len(key.encode("utf-8"))
                visit(item, depth + 1)
        elif type(current) is list:
            if len(current) > MAX_JSON_NODES:
                raise ValueError("JSON exceeds structural limits")
            for item in current:
                visit(item, depth + 1)
        elif type(current) is str:
            if len(current) > MAX_JSON_BYTES:
                raise ValueError("JSON string exceeds size limit")
            size += len(current.encode("utf-8"))
        elif type(current) is float:
            if not math.isfinite(current):
                raise ValueError("JSON numbers must be finite")
        elif current is not None and type(current) not in (bool, int):
            raise ValueError("Only JSON values are allowed")
        if size > MAX_JSON_BYTES:
            raise ValueError("JSON exceeds 64 KiB")

    visit(value, 0)
    try:
        encoded = _canonical(value).encode("utf-8")
    except (ValueError, UnicodeError, OverflowError) as error:
        raise ValueError("Invalid JSON encoding") from error
    if len(encoded) > MAX_JSON_BYTES:
        raise ValueError("JSON exceeds 64 KiB")
    return json.loads(encoded)


class RefTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    step_id: Identifier
    path: list[StrictStr | StrictInt] = Field(max_length=MAX_REF_PATH)

    @field_validator("path")
    @classmethod
    def bounded_path(cls, value: list[str | int]) -> list[str | int]:
        for segment in value:
            if isinstance(segment, str):
                if not segment or len(segment) > 256 or segment.startswith("__"):
                    raise ValueError("Invalid reference key")
            elif not 0 <= segment <= 65535:
                raise ValueError("Invalid reference index")
        return value


class Ref(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    target: RefTarget = Field(alias="$ref")


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    step_id: Identifier
    tool_name: Identifier
    arguments: dict[str, Any]
    depends_on: list[Identifier] = Field(default_factory=list, max_length=MAX_STEPS)
    # Ordering-only dependencies: wait for the step to settle, but its failure does not
    # mark this step dependency_failed. Refs must still target hard ancestors.
    after: list[Identifier] = Field(default_factory=list, max_length=MAX_STEPS)
    goal: str = Field(default="", max_length=2048)

    @field_validator("arguments", mode="before")
    @classmethod
    def bounded_arguments(cls, value: Any) -> Any:
        return _json_copy(value)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    steps: list[PlanStep] = Field(min_length=1, max_length=MAX_STEPS)


class ExecutionScope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, str_max_length=2048)

    owner_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    market: str = Field(min_length=1)
    currency: str = Field(min_length=1)
    data_mode: str = Field(min_length=1)
    source: str = Field(min_length=1)
    authorization_scope: str = Field(min_length=1)
    context_fingerprint: str | None = None


@dataclass(frozen=True)
class ToolSpec:
    argument_model: type[BaseModel]
    handler: Callable[[BaseModel], Awaitable[dict]]
    version: str
    reusable: bool = True
    read_only: bool = True
    ttl: float = 900

    def __post_init__(self) -> None:
        if not isinstance(self.argument_model, type) or not issubclass(
            self.argument_model, BaseModel
        ):
            raise ValueError("Tool arguments must be a Pydantic model class")
        if not callable(self.handler) or not isinstance(self.version, str) or not self.version:
            raise ValueError("Tool handler and implementation version are required")
        if type(self.read_only) is not bool or type(self.reusable) is not bool:
            raise ValueError("Tool permissions must be booleans")
        if type(self.ttl) not in (int, float) or not math.isfinite(self.ttl) or self.ttl < 0:
            raise ValueError("Tool TTL must be finite, nonnegative seconds")
        if self.ttl > 365 * 24 * 60 * 60:
            raise ValueError("Tool TTL cannot exceed one year")


class StepResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    step_id: Identifier
    tool_name: Identifier
    status: Literal["succeeded", "failed", "dependency_failed", "blocked"]
    output: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    fingerprint: Fingerprint
    dependency_fingerprints: dict[str, Fingerprint]
    scope_fingerprint: Fingerprint
    tool_version: str
    expires_at: AwareDatetime
    reused: bool = False
    reason: str

    @field_validator("output", "error", mode="before")
    @classmethod
    def bounded_payload(cls, value: Any) -> Any:
        return _json_copy(value)

    @field_validator("expires_at")
    @classmethod
    def utc_expiry(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def consistent_status(self) -> "StepResult":
        if self.status == "succeeded":
            if self.output is None or self.error is not None:
                raise ValueError("Successful results require output and no error")
        elif self.output is not None or self.error is None or self.reused:
            raise ValueError("Unsuccessful results require an error and cannot be reused")
        return self


def _refs(value: Any) -> list[RefTarget]:
    if isinstance(value, dict):
        if "$ref" in value:
            try:
                return [Ref.model_validate(value).target]
            except ValidationError:
                raise PlanValidationError("Malformed Ref") from None
        return [target for item in value.values() for target in _refs(item)]
    if isinstance(value, list):
        return [target for item in value for target in _refs(item)]
    return []


def _schema_accepts(value: Any, schema: Any, root: dict, depth: int = 0) -> bool:
    if schema is False:
        return False
    if isinstance(value, dict) and "$ref" in value:
        return True
    if depth > 64:
        raise PlanValidationError("Tool schema exceeds validation depth")
    if isinstance(schema, bool):
        return schema
    if "$ref" in schema:
        reference = schema["$ref"]
        if not reference.startswith("#/$defs/"):
            raise PlanValidationError("Only local tool schema references are allowed")
        target = root.get("$defs", {}).get(reference.removeprefix("#/$defs/"))
        if target is None or not _schema_accepts(value, target, root, depth + 1):
            return False
    for keyword in ("anyOf", "oneOf"):
        if keyword in schema and not any(
            _schema_accepts(value, branch, root, depth + 1) for branch in schema[keyword]
        ):
            return False
    if "allOf" in schema and not all(
        _schema_accepts(value, branch, root, depth + 1) for branch in schema["allOf"]
    ):
        return False
    expected = schema.get("type")
    types = {
        "object": type(value) is dict,
        "array": type(value) is list,
        "string": type(value) is str,
        "integer": type(value) is int,
        "number": type(value) in (int, float),
        "boolean": type(value) is bool,
        "null": value is None,
    }
    if expected is not None:
        choices = expected if isinstance(expected, list) else [expected]
        if not any(types.get(choice, False) for choice in choices):
            return False
    if "const" in schema and _canonical(value) != _canonical(schema["const"]):
        return False
    if "enum" in schema and not any(
        _canonical(value) == _canonical(choice) for choice in schema["enum"]
    ):
        return False
    if isinstance(value, dict):
        if any(key not in value for key in schema.get("required", [])):
            return False
        if len(value) < schema.get("minProperties", 0):
            return False
        if len(value) > schema.get("maxProperties", MAX_JSON_NODES):
            return False
        properties = schema.get("properties", {})
        for key, item in value.items():
            child_schema = properties.get(key, schema.get("additionalProperties", True))
            if not _schema_accepts(item, child_schema, root, depth + 1):
                return False
    elif isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", MAX_JSON_NODES):
            return False
        prefix = schema.get("prefixItems", [])
        for index, item in enumerate(value):
            child_schema = prefix[index] if index < len(prefix) else schema.get("items", True)
            if not _schema_accepts(item, child_schema, root, depth + 1):
                return False
    elif isinstance(value, str):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", MAX_JSON_BYTES):
            return False
        if "pattern" in schema and not re.search(schema["pattern"], value):
            return False
    elif type(value) in (int, float):
        if "minimum" in schema and value < schema["minimum"]:
            return False
        if "maximum" in schema and value > schema["maximum"]:
            return False
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            return False
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            return False
    return True


def validate_plan(plan: Plan, specs: Mapping[str, ToolSpec]) -> list[list[str]]:
    if not 1 <= len(plan.steps) <= MAX_STEPS:
        raise PlanValidationError("Plans require one to twelve steps")
    steps = {step.step_id: step for step in plan.steps}
    if len(steps) != len(plan.steps):
        raise PlanValidationError("Step IDs must be unique")
    references = {}
    for step in plan.steps:
        spec = specs.get(step.tool_name)
        if spec is None or not spec.read_only:
            raise PlanValidationError("Tool is not in the read-only whitelist")
        if len(set(step.depends_on)) != len(step.depends_on):
            raise PlanValidationError("Dependencies must be unique")
        if len(set(step.after)) != len(step.after):
            raise PlanValidationError("Ordering dependencies must be unique")
        if any(dependency not in steps for dependency in (*step.depends_on, *step.after)):
            raise PlanValidationError("Dependency does not exist")
        if set(step.depends_on) & set(step.after):
            raise PlanValidationError("A step cannot be both a hard and an ordering dependency")
        try:
            arguments = _json_copy(step.arguments)
            references[step.step_id] = _refs(arguments)
            if references[step.step_id]:
                schema = spec.argument_model.model_json_schema()
                if not _schema_accepts(arguments, schema, schema):
                    raise PlanValidationError("Static arguments do not match the tool schema")
            else:
                spec.argument_model.model_validate(arguments)
        except PlanValidationError:
            raise
        except (TypeError, ValueError):
            raise PlanValidationError("Arguments do not match the tool schema") from None
    layers: list[list[str]] = []
    ancestors: dict[str, set[str]] = {}
    settled: set[str] = set()
    pending = set(steps)
    while pending:
        ready = [
            step.step_id
            for step in plan.steps
            if step.step_id in pending
            and all(parent in settled for parent in (*step.depends_on, *step.after))
        ]
        if not ready:
            raise PlanValidationError("Plan contains a dependency cycle")
        for identifier in ready:
            ancestors[identifier] = set(steps[identifier].depends_on)
            for dependency in steps[identifier].depends_on:
                ancestors[identifier].update(ancestors[dependency])
            if any(
                target.step_id not in ancestors[identifier] for target in references[identifier]
            ):
                raise PlanValidationError("Ref must target a declared ancestor")
        pending.difference_update(ready)
        settled.update(ready)
        layers.append(ready)
    return layers


def _resolve(value: Any, results: dict[str, StepResult]) -> Any:
    if isinstance(value, dict):
        if "$ref" in value:
            target = Ref.model_validate(value).target
            result = results[target.step_id]
            if result.status != "succeeded":
                raise ValueError("Reference target did not succeed")
            resolved: Any = result.output
            for segment in target.path:
                if type(segment) is str and type(resolved) is dict:
                    resolved = resolved[segment]
                elif type(segment) is int and type(resolved) is list:
                    resolved = resolved[segment]
                else:
                    raise ValueError("Reference path type does not match JSON container")
            return _json_copy(resolved)
        return {key: _resolve(item, results) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve(item, results) for item in value]
    return value


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


BLOCKED_CODES = frozenset(
    {
        "authentication_missing",
        "authentication_failed",
        "authorization_denied",
        "access_not_approved",
        "storage_not_approved",
        "login_required",
        "not_configured",
        "configuration_blocked",
        "forbidden_tool",
        "unauthorized",
        "forbidden",
    }
)
STOP_CODES = frozenset({"budget_exhausted", "budget_exceeded", "cancelled", "canceled", "stopped"})
SOURCE_CODES = BLOCKED_CODES | frozenset(
    {
        "invalid_arguments",
        "rate_limited",
        "unavailable",
        "timeout",
        "no_match",
        "no_matching_results",
        "parse_error",
        "evidence_insufficient",
        "response_too_large",
        "protocol_error",
        "source_error",
        "remote_error",
        "busy",
        "configuration_changed",
        "source_notice",
    }
)


class DagExecutor:
    def __init__(
        self,
        specs: Mapping[str, ToolSpec],
        scope: ExecutionScope,
        concurrency: int = 3,
        before_step: Callable[[PlanStep], Awaitable[None]] | None = None,
        on_result: Callable[[StepResult], Awaitable[None]] | None = None,
        event: Callable[[str, dict], Awaitable[None]] | None = None,
    ) -> None:
        if type(concurrency) is not int or not 1 <= concurrency <= 3:
            raise ValueError("DAG concurrency must be between one and three")
        self.specs = dict(specs)
        self.scope = ExecutionScope.model_validate(scope.model_dump())
        self.scope_fingerprint = _digest(self.scope.model_dump(mode="json"))
        self.before_step = before_step
        self.on_result = on_result
        self.event = event
        self._semaphore = asyncio.Semaphore(concurrency)

    async def execute(
        self, plan: Plan, previous: dict[str, StepResult] | None = None
    ) -> dict[str, StepResult]:
        try:
            snapshot = Plan.model_validate(plan.model_dump())
        except (TypeError, ValueError):
            raise PlanValidationError("Plan structure is invalid") from None
        layers = validate_plan(snapshot, self.specs)
        steps = {step.step_id: step for step in snapshot.steps}
        cached = {
            identifier: StepResult.model_validate(result.model_dump(mode="json"))
            for identifier, result in (previous or {}).items()
        }
        results: dict[str, StepResult] = {}
        for layer in layers:
            tasks = [
                asyncio.create_task(self._run_step(steps[identifier], results, cached))
                for identifier in layer
            ]
            try:
                completed = await asyncio.gather(*tasks)
            except BaseException:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                raise
            results.update((result.step_id, result) for result in completed)
        return {step.step_id: results[step.step_id] for step in snapshot.steps}

    def _fingerprint(
        self,
        step: PlanStep,
        arguments: dict,
        dependencies: dict[str, str],
        status: str,
        output: dict | None,
        error: dict | None,
    ) -> str:
        spec = self.specs[step.tool_name]
        definition = step.model_dump(mode="json")
        definition["depends_on"] = sorted(step.depends_on)
        definition["after"] = sorted(step.after)
        return _digest(
            {
                "format": 1,
                "step": definition,
                "resolved_arguments": arguments,
                "dependencies": dependencies,
                "scope": self.scope_fingerprint,
                "tool_version": spec.version,
                "ttl": spec.ttl,
                "status": status,
                "output": output,
                "error": error,
            }
        )

    def _reuse_reason(
        self,
        step: PlanStep,
        arguments: dict,
        dependencies: dict[str, str],
        results: dict[str, StepResult],
        previous: StepResult | None,
    ) -> str:
        spec = self.specs[step.tool_name]
        if not spec.reusable:
            return "not_reusable"
        if any(not results[parent].reused for parent in (*step.depends_on, *step.after)):
            return "upstream_refreshed"
        if previous is None:
            return "cache_missing"
        if previous.step_id != step.step_id or previous.tool_name != step.tool_name:
            return "tool_changed"
        if previous.status != "succeeded":
            return "previous_failed"
        if previous.scope_fingerprint != self.scope_fingerprint:
            return "scope_changed"
        if previous.tool_version != spec.version:
            return "tool_version_changed"
        if previous.expires_at <= datetime.now(UTC):
            return "expired"
        if previous.dependency_fingerprints != dependencies:
            return "dependency_changed"
        expected = self._fingerprint(
            step, arguments, dependencies, "succeeded", previous.output, None
        )
        if previous.fingerprint != expected:
            return "plan_or_arguments_changed"
        return "cache_hit"

    async def _emit(self, kind: str, payload: dict) -> None:
        if self.event is not None:
            await self.event(kind, payload)

    async def _publish(self, result: StepResult) -> StepResult:
        if self.on_result is not None:
            await self.on_result(result.model_copy(deep=True))
        await self._emit(
            "step_reused" if result.reused else "step_finished",
            {
                "step_id": result.step_id,
                "tool_name": result.tool_name,
                "status": result.status,
                "reused": result.reused,
                "reason": result.reason,
                "fingerprint": result.fingerprint,
            },
        )
        return result

    def _result(
        self,
        step: PlanStep,
        arguments: dict,
        dependencies: dict[str, str],
        results: dict[str, StepResult],
        status: str,
        reason: str,
        output: dict | None = None,
        error: dict | None = None,
    ) -> StepResult:
        spec = self.specs[step.tool_name]
        expiry = datetime.now(UTC)
        if status == "succeeded":
            expiry += timedelta(seconds=spec.ttl)
            expiry = min(
                [
                    expiry,
                    *(results[parent].expires_at for parent in (*step.depends_on, *step.after)),
                ]
            )
        return StepResult(
            step_id=step.step_id,
            tool_name=step.tool_name,
            status=status,
            output=output,
            error=error,
            fingerprint=self._fingerprint(step, arguments, dependencies, status, output, error),
            dependency_fingerprints=dependencies,
            scope_fingerprint=self.scope_fingerprint,
            tool_version=spec.version,
            expires_at=expiry,
            reason=reason,
        )

    async def _run_step(
        self,
        step: PlanStep,
        results: dict[str, StepResult],
        previous: dict[str, StepResult],
    ) -> StepResult:
        async with self._semaphore:
            if self.before_step is not None:
                await self.before_step(step.model_copy(deep=True))
            dependencies = {
                parent: results[parent].fingerprint for parent in (*step.depends_on, *step.after)
            }
            if any(results[parent].status != "succeeded" for parent in step.depends_on):
                return await self._publish(
                    self._result(
                        step,
                        step.arguments,
                        dependencies,
                        results,
                        "dependency_failed",
                        "dependency_failed",
                        error={
                            "code": "dependency_failed",
                            "message": "A required dependency did not succeed.",
                        },
                    )
                )
            spec = self.specs[step.tool_name]
            try:
                resolved = _json_copy(_resolve(step.arguments, results))
            except (KeyError, IndexError, TypeError, ValueError):
                return await self._publish(
                    self._result(
                        step,
                        step.arguments,
                        dependencies,
                        results,
                        "failed",
                        "invalid_reference",
                        error={
                            "code": "invalid_reference",
                            "message": "Ref could not be resolved.",
                        },
                    )
                )
            try:
                arguments = spec.argument_model.model_validate(resolved)
                normalized = _json_copy(arguments.model_dump(mode="json"))
            except (TypeError, ValueError):
                return await self._publish(
                    self._result(
                        step,
                        resolved,
                        dependencies,
                        results,
                        "failed",
                        "invalid_arguments",
                        error={
                            "code": "invalid_arguments",
                            "message": "Resolved arguments do not match the tool schema.",
                        },
                    )
                )
            reason = self._reuse_reason(
                step, normalized, dependencies, results, previous.get(step.step_id)
            )
            if reason == "cache_hit":
                return await self._publish(
                    previous[step.step_id].model_copy(update={"reused": True, "reason": reason})
                )
            await self._emit(
                "step_started",
                {"step_id": step.step_id, "tool_name": step.tool_name, "reason": reason},
            )
            status = "succeeded"
            output = None
            error = None
            try:
                raw_output = await spec.handler(arguments)
            except (TimeoutError, BudgetExceeded, Stopped):
                raise
            except SourceError as caught:
                if caught.code in STOP_CODES:
                    raise
                status = "blocked" if caught.code in BLOCKED_CODES else "failed"
                code = caught.code if caught.code in SOURCE_CODES else "source_error"
                error = {
                    "code": code,
                    "message": "Tool access blocked."
                    if status == "blocked"
                    else "Tool source failed.",
                }
            except Exception:
                status = "failed"
                error = {"code": "tool_failed", "message": "Tool execution failed."}
            else:
                try:
                    if type(raw_output) is not dict:
                        raise ValueError("Tool output must be a JSON object")
                    output = _json_copy(raw_output)
                except (TypeError, ValueError):
                    status = "failed"
                    error = {
                        "code": "invalid_output",
                        "message": "Tool output is not bounded JSON.",
                    }
            return await self._publish(
                self._result(step, normalized, dependencies, results, status, reason, output, error)
            )
