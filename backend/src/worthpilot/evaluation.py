"""Versioned regression set and quality metrics (PRD L1/L2).

The regression set lives in ``evaluation_cases.json`` as data: it covers twelve
categories of behaviour and exercises the deterministic layers (intake, reference
resolution, consent parsing, memory rules, model output validation, source failure
shape). It runs without network, without a model and without a database, so it can
be executed on every build and compared across versions.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from worthpilot.adapters import SourceError
from worthpilot.agent import AgentAction
from worthpilot.consent import parse_consent_reply
from worthpilot.intake import (
    RequestDraft,
    classify_intent,
    merge,
    next_question_key,
    resolve_reference,
    to_request,
)
from worthpilot.memory import extract_candidates

CASES_PATH = Path(__file__).with_name("evaluation_cases.json")

# PRD section 11 targets. The regression set must pass every case; these targets
# are the system-level goals the evaluation and acceptance reports compare against.
METRIC_TARGETS: dict[str, float] = {
    "intent_accuracy": 0.95,
    "tool_param_validity": 0.98,
    "unauthorized_restricted_access": 0,
    "price_traceability": 1.0,
    "external_link_traceability": 1.0,
    "cross_user_data": 0,
    "valid_decision_completion": 0.70,
    "top3_relevance": 0.85,
    "first_round_validation_pass": 0.90,
    "repeat_clarification": 0.03,
    "fabricated_fact_escape": 0,
    "source_mislabeling": 0,
}


def load_cases(path: Path | None = None) -> dict:
    target = path or CASES_PATH
    return json.loads(target.read_text(encoding="utf-8"))


def _same_value(left: Any, right: Any) -> bool:
    if isinstance(left, (int, float, str, Decimal)) and isinstance(
        right, (int, float, str, Decimal)
    ):
        try:
            return Decimal(str(left)) == Decimal(str(right))
        except (InvalidOperation, ValueError):
            return left == right
    return left == right


def _check_intent(case: dict) -> tuple[bool, str]:
    data = case["input"]
    actual = classify_intent(data["message"], has_context=bool(data.get("has_context")))
    expected = case["expected"]["intent"]
    return actual == expected, f"intent {actual!r} != {expected!r}"


def _check_flow(case: dict) -> tuple[bool, str]:
    draft: RequestDraft | None = None
    awaiting: str | None = None
    for message in case["input"]["messages"]:
        draft = merge(draft, message, awaiting=awaiting)
        awaiting = next_question_key(draft)
    expected = case["expected"]
    if awaiting != expected["awaiting"]:
        return False, f"awaiting {awaiting!r} != {expected['awaiting']!r}"
    if "request" in expected:
        if awaiting is not None:
            return False, "draft is incomplete, request cannot be formed"
        try:
            payload = to_request(draft).model_dump(mode="json")
        except ValueError as error:
            return False, f"to_request failed: {error}"
        for field, value in expected["request"].items():
            if not _same_value(payload.get(field), value):
                return False, f"request.{field} {payload.get(field)!r} != {value!r}"
    return True, ""


def _check_reference(case: dict) -> tuple[bool, str]:
    data = case["input"]
    actual = resolve_reference(data["message"], data["candidates"])
    expected = case["expected"]["resolved"]
    return actual == expected, f"resolved {actual!r} != {expected!r}"


def _check_consent(case: dict) -> tuple[bool, str]:
    actual = parse_consent_reply(case["input"]["message"])
    expected = case["expected"]["decision"]
    return actual == expected, f"decision {actual!r} != {expected!r}"


def _check_memory(case: dict) -> tuple[bool, str]:
    candidates = extract_candidates(case["input"]["message"])
    expected = case["expected"]
    if "count" in expected and len(candidates) != expected["count"]:
        return False, f"candidates {len(candidates)} != {expected['count']}"
    for field, key in (("kinds", "kind"), ("statuses", "status"), ("sources", "source")):
        if field in expected:
            actual = [item[key] for item in candidates]
            if actual != expected[field]:
                return False, f"{field} {actual!r} != {expected[field]!r}"
    return True, ""


def _check_model_output(case: dict) -> tuple[bool, str]:
    expected = case["expected"]
    try:
        action = AgentAction.model_validate_json(case["input"]["text"])
    except (ValidationError, ValueError):
        if expected["valid"]:
            return False, "valid action was rejected"
        return True, ""
    if not expected["valid"]:
        return False, "invalid action was accepted"
    if "action" in expected and action.action != expected["action"]:
        return False, f"action {action.action!r} != {expected['action']!r}"
    return True, ""


def _check_source_failure(case: dict) -> tuple[bool, str]:
    data = case["input"]
    public = SourceError(data["code"], data["message"]).public()
    expected = case["expected"]
    if sorted(public) != sorted(expected["keys"]):
        return False, f"public keys {sorted(public)!r} != {expected['keys']!r}"
    if public != expected["public"]:
        return False, f"public payload {public!r} != {expected['public']!r}"
    return True, ""


CHECKS = {
    "intent": _check_intent,
    "flow": _check_flow,
    "reference": _check_reference,
    "consent": _check_consent,
    "memory": _check_memory,
    "model_output": _check_model_output,
    "source_failure": _check_source_failure,
}


def evaluate(dataset: dict | None = None) -> dict:
    """Run every regression case and return a versioned pass/fail report."""
    data = dataset if dataset is not None else load_cases()
    categories = list(data["categories"])
    summary = {name: {"total": 0, "passed": 0} for name in categories}
    failures: list[dict] = []
    for case in data["cases"]:
        category = case["category"]
        if category not in summary:
            summary[category] = {"total": 0, "passed": 0}
        summary[category]["total"] += 1
        check = CHECKS.get(case["kind"])
        if check is None:
            ok, detail = False, f"unknown case kind {case['kind']!r}"
        else:
            ok, detail = check(case)
        if ok:
            summary[category]["passed"] += 1
        else:
            failures.append({"id": case["id"], "category": category, "detail": detail})
    total = sum(item["total"] for item in summary.values())
    passed = sum(item["passed"] for item in summary.values())
    return {
        "version": data["version"],
        "total": total,
        "passed": passed,
        "failed": failures,
        "passed_all": not failures,
        "categories": summary,
        "targets": METRIC_TARGETS,
    }


__all__ = ["CASES_PATH", "METRIC_TARGETS", "evaluate", "load_cases"]
