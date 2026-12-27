import copy
import importlib.util
import json

import pytest

from worthpilot.config import ROOT

specification = importlib.util.spec_from_file_location(
    "dag_live_acceptance", ROOT / "scripts" / "dag-live-acceptance.py"
)
acceptance = importlib.util.module_from_spec(specification)
specification.loader.exec_module(acceptance)


@pytest.fixture(autouse=True)
def prohibit_live_subprocesses(monkeypatch):
    def denied(*_arguments, **_options):
        pytest.fail("Acceptance unit tests must not start subprocesses or network clients")

    monkeypatch.setattr(acceptance.subprocess, "run", denied)
    monkeypatch.setattr(acceptance.subprocess, "Popen", denied)
    monkeypatch.setattr(acceptance.httpx, "Client", denied)


@pytest.fixture
def successful_receipts():
    return {
        "run": {
            "agent_engine": "dag",
            "data_mode": "live",
            "model_mode": "live",
            "status": "partial",
            "report": {"comparisons": ["offline-test"]},
            "model_calls": 3,
            "tool_calls": 7,
        },
        "evidence": [{"source_kind": "shop_public_catalog", "data_mode": "live"}],
        "events": [
            {
                "kind": "model_usage",
                "step_id": phase,
                "summary": json.dumps(
                    {
                        "input_tokens": 10,
                        "output_tokens": 20,
                        "total_tokens": 30,
                    }
                ),
            }
            for phase in ("planner", "reviewer", "answer_audit")
        ],
        "records": [
            {
                "kind": "plan",
                "payload": {
                    "origin": "model",
                    "steps": [
                        {"arguments": {"item_ids": {"$ref": {"step_id": "search", "path": []}}}}
                    ],
                },
            },
            {"kind": "review", "payload": {"decision": "finish"}},
            {
                "kind": "audit",
                "payload": {
                    "method": "llm_and_rules",
                    "verdict": "valid",
                    "reason": "rules_and_model_valid",
                },
            },
        ],
        "allowance": 4,
    }


def test_complete_receipt_requires_all_checks(successful_receipts):
    checks, audit, totals = acceptance.assess(**successful_receipts)
    assert len(checks) == 8 and all(checks.values())
    assert audit["method"] == "llm_and_rules"
    assert totals == {"input_tokens": 30, "output_tokens": 60, "total_tokens": 90}


@pytest.mark.parametrize(
    "change",
    [
        "legacy",
        "scripted",
        "template",
        "no_ref",
        "demo_evidence",
        "no_evidence",
        "no_review",
        "no_usage",
        "rules_fallback",
        "invalid_audit",
        "no_report",
        "over_model_budget",
        "over_tool_budget",
        "boolean_model_count",
    ],
)
def test_partial_or_fake_receipts_cannot_pass(successful_receipts, change):
    data = copy.deepcopy(successful_receipts)
    if change == "legacy":
        data["run"]["agent_engine"] = "action_loop"
    elif change == "scripted":
        data["run"]["model_mode"] = "scripted"
    elif change == "template":
        data["records"][0]["payload"]["origin"] = "template"
    elif change == "no_ref":
        data["records"][0]["payload"]["steps"] = []
    elif change == "demo_evidence":
        data["evidence"][0]["data_mode"] = "demo"
    elif change == "no_evidence":
        data["evidence"] = []
    elif change == "no_review":
        data["records"] = [row for row in data["records"] if row["kind"] != "review"]
    elif change == "no_usage":
        data["events"] = []
    elif change == "rules_fallback":
        data["records"][-1]["payload"]["method"] = "rules_fallback"
    elif change == "invalid_audit":
        data["records"][-1]["payload"]["verdict"] = "invalid"
    elif change == "no_report":
        data["run"]["report"] = None
    elif change == "over_model_budget":
        data["run"]["model_calls"] = 5
    elif change == "over_tool_budget":
        data["run"]["tool_calls"] = 13
    else:
        data["run"]["model_calls"] = True
    checks, _, _ = acceptance.assess(**data)
    assert not all(checks.values())


def test_reservation_survives_crash_and_does_not_reset(tmp_path):
    path = tmp_path / "authorization.json"
    ledger = {"attempts": []}
    _, remaining = acceptance.reserve(ledger, 4)
    assert remaining == 4
    acceptance.write_json(path, ledger)
    with pytest.raises(ValueError, match="exhausted"):
        acceptance.reserve(json.loads(path.read_text()), 4)
    assert path.stat().st_mode & 0o777 == 0o600


def test_only_unused_calls_can_be_reserved():
    ledger = {"attempts": [{"reserved_calls": 3, "status": "failed"}]}
    attempt, remaining = acceptance.reserve(ledger, 4)
    assert attempt["reserved_calls"] == remaining == 1
    with pytest.raises(ValueError, match="exhausted"):
        acceptance.reserve(ledger, 4)


def test_full_acceptance_does_not_start_without_three_remaining_calls(tmp_path, monkeypatch):
    def prohibited_collection(*_arguments):
        pytest.fail("Offline test must never launch real collection")

    monkeypatch.setattr(acceptance, "collect", prohibited_collection)
    path = tmp_path / "authorization.json"
    ledger = {"attempts": [{"reserved_calls": 2, "status": "failed"}]}
    acceptance.write_json(path, ledger)
    with pytest.raises(SystemExit, match="Fewer than 3 authorized calls"):
        acceptance.execute(tmp_path, 4)
    assert json.loads(path.read_text()) == ledger
    assert not (tmp_path / "receipt.json").exists()


@pytest.mark.parametrize("count", [-1, True, 5, "0"])
def test_malformed_accounting_fails_closed(count):
    with pytest.raises(ValueError, match="Invalid authorization"):
        acceptance.reserve({"attempts": [{"reserved_calls": count}]}, 4)
