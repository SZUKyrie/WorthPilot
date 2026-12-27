import json
import os
import socket
from pathlib import Path

import pytest

from worthpilot import config
from worthpilot.config import DAG_ACCEPTANCE_CHECKS, DAG_ACCEPTANCE_MAX_BYTES, Settings


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject_network(*args, **kwargs):
        raise AssertionError("Acceptance reader tests must remain offline")

    monkeypatch.setattr(socket.socket, "connect", reject_network)
    monkeypatch.setattr(socket, "create_connection", reject_network)


@pytest.fixture
def receipt_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "unrelated-storage",
        agent_engine="dag",
        data_mode="demo",
        model_mode="scripted",
        allow_model_calls=False,
        allow_shop_calls=False,
        allow_ebay_calls=False,
        allow_jd_calls=False,
        allow_xhs_calls=False,
        OPENAI_API_KEY="private-config-key",
    )


@pytest.fixture
def receipt():
    return {
        "schema_version": 1,
        "status": "passed",
        "agent_engine": "dag",
        "data_mode": "live",
        "model_mode": "live",
        "source": "shop_catalog",
        "started_at": "2026-12-23T08:00:00+00:00",
        "finished_at": "2026-12-23T08:01:00Z",
        "run_id": "test-dag-run",
        "session_id": "test-dag-session",
        "run_status": "partial",
        "model_calls": 4,
        "tool_calls": 12,
        "token_usage": {"input_tokens": 6000, "output_tokens": 1687, "total_tokens": 7687},
        "audit": {"method": "llm_and_rules", "verdict": "valid", "reason": "private-audit-text"},
        "checks": dict.fromkeys(DAG_ACCEPTANCE_CHECKS, True),
        "report": {"summary": "private-report"},
        "evidence": [{"raw": "private-evidence"}],
        "events": [{"summary": "private-events"}],
        "execution": [{"reason": "private-execution"}],
        "api_key": "private-provider-key",
    }


@pytest.fixture
def receipt_file(receipt_settings, receipt):
    filename = config.ROOT / ".data" / "dag-live-acceptance" / "receipt.json"
    filename.parent.mkdir(parents=True)
    filename.write_text(json.dumps(receipt), encoding="utf-8")
    return filename


def write_receipt(filename, receipt):
    filename.write_text(json.dumps(receipt), encoding="utf-8")


def test_valid_receipt_is_public_metadata_only(receipt_settings, receipt_file, receipt):
    receipt["token_usage"]["raw"] = "private-tokens"
    receipt["audit"]["api_key"] = "private-audit-key"
    write_receipt(receipt_file, receipt)
    public = receipt_settings.public()
    accepted = receipt_settings.dag_acceptance()
    assert public["dag_acceptance"] == accepted
    assert public["dag_live_verification"] == "passed"
    assert public["dag_acceptance_attempt"] is None
    assert receipt_settings.dag_acceptance_attempt() is None
    assert set(accepted) == {
        "schema_version",
        "status",
        "agent_engine",
        "data_mode",
        "model_mode",
        "source",
        "started_at",
        "finished_at",
        "run_id",
        "session_id",
        "run_status",
        "model_calls",
        "tool_calls",
        "token_usage",
        "audit",
        "checks",
    }
    assert accepted["audit"] == {"method": "llm_and_rules", "verdict": "valid"}
    assert set(accepted["token_usage"]) == {"input_tokens", "output_tokens", "total_tokens"}
    assert accepted["checks"] == dict.fromkeys(DAG_ACCEPTANCE_CHECKS, True)
    assert "private-" not in json.dumps(public)


@pytest.mark.parametrize("run_status", ["succeeded", "partial"])
def test_supported_published_statuses(receipt_settings, receipt_file, receipt, run_status):
    receipt["run_status"] = run_status
    write_receipt(receipt_file, receipt)
    assert receipt_settings.dag_acceptance()["run_status"] == run_status


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", True),
        ("schema_version", "1"),
        ("schema_version", 2),
        ("status", "failed"),
        ("status", "running"),
        ("agent_engine", "action_loop"),
        ("data_mode", "demo"),
        ("model_mode", "scripted"),
        ("source", "jd_union"),
        ("run_status", "failed"),
        ("run_status", []),
        ("model_calls", 5),
        ("model_calls", 0),
        ("model_calls", -1),
        ("model_calls", True),
        ("model_calls", 2.0),
        ("model_calls", "2"),
        ("tool_calls", 13),
        ("tool_calls", 0),
        ("tool_calls", -1),
        ("tool_calls", False),
        ("run_id", ""),
        ("run_id", {}),
        ("run_id", "https://private-host/key"),
        ("session_id", None),
        ("session_id", "../private-file"),
        ("started_at", "invalid"),
        ("started_at", 123),
        ("started_at", "2026-12-23T09:00:00Z"),
        ("finished_at", "2026-12-23T08:01:00"),
        ("finished_at", []),
        ("checks", []),
        ("audit", None),
        ("audit.method", "rules_fallback"),
        ("audit.verdict", "invalid"),
        ("audit.reason", {}),
        ("token_usage", None),
        ("token_usage.input_tokens", True),
        ("token_usage.output_tokens", -1),
        ("token_usage.total_tokens", 7688),
        ("token_usage.total_tokens", "7687"),
        ("token_usage.total_tokens", None),
    ],
)
def test_malformed_contract_is_not_acceptance(
    receipt_settings, receipt_file, receipt, field, value
):
    document = receipt
    parts = field.split(".")
    for part in parts[:-1]:
        document = document[part]
    document[parts[-1]] = value
    write_receipt(receipt_file, receipt)
    assert receipt_settings.dag_acceptance() is None
    assert receipt_settings.dag_acceptance_attempt() is None
    assert receipt_settings.public()["dag_live_verification"] == "not_verified"


@pytest.mark.parametrize("check", DAG_ACCEPTANCE_CHECKS)
@pytest.mark.parametrize("value", [False, 1, "true", None])
def test_every_check_must_be_exactly_true(receipt_settings, receipt_file, receipt, check, value):
    receipt["checks"][check] = value
    write_receipt(receipt_file, receipt)
    assert receipt_settings.dag_acceptance() is None
    assert receipt_settings.public()["dag_live_verification"] == "not_verified"


@pytest.mark.parametrize("check", DAG_ACCEPTANCE_CHECKS)
def test_no_check_can_be_missing(receipt_settings, receipt_file, receipt, check):
    del receipt["checks"][check]
    write_receipt(receipt_file, receipt)
    assert receipt_settings.dag_acceptance() is None


def test_extra_check_cannot_redefine_the_contract(receipt_settings, receipt_file, receipt):
    receipt["checks"]["invented_check"] = True
    write_receipt(receipt_file, receipt)
    assert receipt_settings.dag_acceptance() is None


@pytest.mark.parametrize(
    "field",
    [
        "schema_version",
        "status",
        "agent_engine",
        "data_mode",
        "model_mode",
        "source",
        "started_at",
        "finished_at",
        "run_id",
        "session_id",
        "run_status",
        "model_calls",
        "tool_calls",
        "token_usage",
        "audit",
        "checks",
    ],
)
def test_required_fields_cannot_be_missing(receipt_settings, receipt_file, receipt, field):
    del receipt[field]
    write_receipt(receipt_file, receipt)
    assert receipt_settings.dag_acceptance() is None


@pytest.mark.parametrize("content", [b"{", b"[]", b"null", b'"text"', b"\xff", b"[" * 1100])
def test_unreadable_json_fails_closed(receipt_settings, receipt_file, content):
    receipt_file.write_bytes(content)
    assert receipt_settings.dag_acceptance() is None
    assert receipt_settings.dag_acceptance_attempt() is None


def test_duplicate_json_fields_are_rejected(receipt_settings, receipt_file):
    original = receipt_file.read_text()
    receipt_file.write_text(
        original.replace('"live_run": true', '"live_run": false, "live_run": true')
    )
    assert receipt_settings.dag_acceptance() is None


@pytest.mark.parametrize(
    "size,accepted", [(DAG_ACCEPTANCE_MAX_BYTES, True), (DAG_ACCEPTANCE_MAX_BYTES + 1, False)]
)
def test_size_limit(receipt_settings, receipt_file, size, accepted):
    content = receipt_file.read_bytes()
    receipt_file.write_bytes(content + b" " * (size - len(content)))
    assert (receipt_settings.dag_acceptance() is not None) is accepted


def test_fixed_path_ignores_data_dir_and_never_falls_back(receipt_settings, receipt_file, receipt):
    alternate = receipt_settings.storage / "dag-live-acceptance" / "receipt.json"
    alternate.parent.mkdir(parents=True)
    write_receipt(alternate, receipt)
    receipt_file.unlink()
    assert receipt_settings.dag_acceptance() is None
    legacy = config.ROOT / ".data" / "live-acceptance" / "receipt.json"
    legacy.parent.mkdir()
    write_receipt(legacy, receipt)
    public = receipt_settings.public()
    assert public["last_acceptance"]["status"] == "passed"
    assert public["dag_acceptance"] is None
    assert public["dag_acceptance_attempt"] is None
    assert public["dag_live_verification"] == "not_verified"


@pytest.mark.parametrize("kind", ["file_symlink", "directory_symlink", "directory", "fifo"])
def test_non_regular_or_redirected_receipts_are_rejected(receipt_settings, receipt_file, kind):
    if kind == "directory_symlink":
        original_directory = receipt_file.parent
        target = original_directory.with_name("other-receipts")
        original_directory.rename(target)
        original_directory.symlink_to(target, target_is_directory=True)
    else:
        target = receipt_file.with_name("other.json")
        receipt_file.rename(target)
        if kind == "file_symlink":
            receipt_file.symlink_to(target)
        elif kind == "directory":
            receipt_file.mkdir()
        else:
            os.mkfifo(receipt_file)
    assert receipt_settings.dag_acceptance() is None


def test_io_failure_fails_closed(receipt_settings, receipt_file, monkeypatch):
    def deny_open(*args, **kwargs):
        raise PermissionError("private-path")

    monkeypatch.setattr(config.os, "open", deny_open)
    assert receipt_settings.dag_acceptance() is None


def test_passed_receipt_does_not_change_source_blockers_or_verification(
    receipt_settings, receipt_file
):
    content = receipt_file.read_bytes()
    receipt_file.unlink()
    previous = receipt_settings.public()
    receipt_file.write_bytes(content)
    current = receipt_settings.public()
    assert current["dag_live_verification"] == "passed"
    for key in ("blockers", "model_blockers", "integrations", "last_acceptance"):
        assert current[key] == previous[key]
    assert all(source["status"] == "blocked" for source in current["integrations"])
    assert all(source["verification"] == "not_verified" for source in current["integrations"])


def failed_attempt(receipt):
    receipt["status"] = "failed"
    receipt["model_calls"] = 2
    receipt["tool_calls"] = 8
    receipt["checks"]["answer_audit"] = False
    receipt["audit"] = {"method": "rules_fallback", "verdict": "valid", "reason": "private-reason"}
    return receipt


def test_seven_of_eight_is_incomplete_not_passed(receipt_settings, receipt_file, receipt):
    write_receipt(receipt_file, failed_attempt(receipt))
    public = receipt_settings.public()
    assert receipt_settings.dag_acceptance() is None
    attempt = receipt_settings.dag_acceptance_attempt()
    assert public["dag_acceptance"] is None
    assert public["dag_acceptance_attempt"] == attempt
    assert public["dag_live_verification"] == "incomplete"
    assert attempt["status"] == "failed"
    assert attempt["model_calls"] == 2 and attempt["tool_calls"] == 8
    assert attempt["token_usage"]["total_tokens"] == 7687
    assert sum(attempt["checks"].values()) == 7
    assert attempt["audit"] == {"method": "rules_fallback", "verdict": "valid"}
    assert "private-" not in json.dumps(public)


@pytest.mark.parametrize(
    "change",
    ["passed_status", "all_checks", "no_live_run", "zero_models", "zero_tools", "bad_budget"],
)
def test_attempt_cannot_manufacture_success(receipt_settings, receipt_file, receipt, change):
    failed_attempt(receipt)
    if change == "passed_status":
        receipt["status"] = "passed"
    elif change == "all_checks":
        receipt["checks"]["answer_audit"] = True
    elif change == "no_live_run":
        receipt["checks"]["live_run"] = False
    elif change == "zero_models":
        receipt["model_calls"] = 0
    elif change == "zero_tools":
        receipt["tool_calls"] = 0
    else:
        receipt["model_calls"] = 5
    write_receipt(receipt_file, receipt)
    assert receipt_settings.dag_acceptance() is None
    assert receipt_settings.dag_acceptance_attempt() is None
    assert receipt_settings.public()["dag_live_verification"] == "not_verified"


def test_attempt_and_legacy_receipt_stay_separate(receipt_settings, receipt_file, receipt):
    legacy = config.ROOT / ".data" / "live-acceptance" / "receipt.json"
    legacy.parent.mkdir()
    write_receipt(legacy, receipt)
    before = receipt_settings.integrations()
    write_receipt(receipt_file, failed_attempt(receipt))
    public = receipt_settings.public()
    assert public["last_acceptance"]["status"] == "passed"
    assert public["dag_acceptance"] is None
    assert public["dag_live_verification"] == "incomplete"
    assert public["integrations"] == before
    assert Path(receipt_file).is_file()
