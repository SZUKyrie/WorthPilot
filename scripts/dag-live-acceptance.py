import argparse
import fcntl
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

from worthpilot.config import ROOT
from worthpilot.domain import utcnow


def write_json(path: Path, value: dict):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w") as target:
        os.chmod(temporary, 0o600)
        json.dump(value, target, ensure_ascii=False, indent=2)
        target.write("\n")
        target.flush()
        os.fsync(target.fileno())
    temporary.replace(path)


def reserve(ledger: dict, allowance: int) -> tuple[dict, int]:
    attempts = ledger["attempts"]
    if allowance != 4 or any(
        type(attempt.get("reserved_calls")) is not int
        or not 0 <= attempt["reserved_calls"] <= allowance
        for attempt in attempts
    ):
        raise ValueError("Invalid authorization ledger")
    remaining = allowance - sum(attempt["reserved_calls"] for attempt in attempts)
    if remaining <= 0:
        raise ValueError("Authorization exhausted; no model request made")
    attempt = {
        "started_at": utcnow().isoformat(),
        "reserved_calls": remaining,
        "status": "running",
    }
    attempts.append(attempt)
    return attempt, remaining


def has_reference(value):
    if isinstance(value, dict):
        return "$ref" in value or any(has_reference(item) for item in value.values())
    if isinstance(value, list):
        return any(has_reference(item) for item in value)
    return False


def assess(run, evidence, events, records, allowance):
    plans = [row["payload"] for row in records if row["kind"] == "plan"]
    reviews = [row["payload"] for row in records if row["kind"] == "review"]
    audits = [row["payload"] for row in records if row["kind"] == "audit"]
    usage = [row for row in events if row["kind"] == "model_usage"]
    audit = audits[-1] if audits else None
    checks = {
        "live_run": all(
            run.get(key) == value
            for key, value in {
                "agent_engine": "dag",
                "data_mode": "live",
                "model_mode": "live",
            }.items()
        ),
        "model_plan": bool(plans)
        and all(plan.get("origin") == "model" for plan in plans)
        and any(row.get("step_id") == "planner" for row in usage),
        "reference_plan": bool(plans)
        and all(has_reference(plan["steps"]) for plan in plans),
        "shop_evidence": bool(evidence)
        and all(
            item["source_kind"] == "shop_public_catalog" and item["data_mode"] == "live"
            for item in evidence
        ),
        "model_review": bool(reviews)
        and any(row.get("step_id") == "reviewer" for row in usage),
        "published_report": run["status"] in {"succeeded", "partial"}
        and bool(run["report"]),
        "answer_audit": bool(audit)
        and audit.get("method") == "llm_and_rules"
        and audit.get("verdict") == "valid"
        and any(row.get("step_id") == "answer_audit" for row in usage),
        "authorized_budget": type(run["model_calls"]) is int
        and 1 <= run["model_calls"] <= allowance
        and type(run["tool_calls"]) is int
        and 1 <= run["tool_calls"] <= 12,
    }
    receipts = [json.loads(row["summary"]) for row in usage]
    totals = {
        key: sum(item[key] for item in receipts)
        if receipts and all(type(item.get(key)) is int for item in receipts)
        else None
        for key in ("input_tokens", "output_tokens", "total_tokens")
    }
    return checks, audit, totals


def available_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-model-requests", type=int, choices=[4], required=True)
    arguments = parser.parse_args()
    directory = ROOT / ".data" / "dag-live-acceptance"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "acceptance.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return execute(directory, arguments.allow_model_requests)


def execute(directory, allowance):
    ledger_path = directory / "authorization.json"
    ledger = (
        json.loads(ledger_path.read_text())
        if ledger_path.exists()
        else {"attempts": []}
    )
    attempt, remaining = reserve(ledger, allowance)
    if remaining < 3:
        raise SystemExit(
            "Fewer than 3 authorized calls remain for planner/reviewer/audit; "
            "no model request made and existing receipts preserved"
        )
    write_json(ledger_path, ledger)
    env = {
        **os.environ,
        "WP_DATA_DIR": str(directory),
        "WP_DATA_MODE": "live",
        "WP_MODEL_MODE": "live",
        "WP_AGENT_ENGINE": "dag",
        "WP_LIVE_SOURCE": "shop",
        "WP_ALLOW_SHOP_CALLS": "true",
        "WP_ALLOW_MODEL_CALLS": "true",
        "WP_MAX_MODEL_CALLS": str(remaining),
        "WP_MAX_TOOL_CALLS": "12",
        "WP_ALLOW_LIVE_CACHE": "false",
        "WP_ALLOW_XHS_CALLS": "false",
        "WP_ALLOW_EBAY_CALLS": "false",
        "WP_ALLOW_JD_CALLS": "false",
        "WP_MEMORY_DATABASE_URL": "",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }
    address = f"http://127.0.0.1:{available_port()}/api/v1"
    receipt = {
        "schema_version": 1,
        "started_at": attempt["started_at"],
        "status": "failed",
        "agent_engine": "dag",
        "data_mode": "live",
        "model_mode": "live",
        "source": "shop_catalog",
        "authorization_limit": allowance,
    }
    try:
        collect(directory, env, address, receipt, remaining)
    except Exception as error:
        receipt["failure_type"] = type(error).__name__
    finally:
        if receipt.get("accounting_complete"):
            attempt["reserved_calls"] = receipt["model_calls"]
        attempt["status"] = receipt["status"]
        receipt["finished_at"] = utcnow().isoformat()
        write_json(ledger_path, ledger)
        write_json(directory / "receipt.json", receipt)
        write_json(directory / f"receipt-{len(ledger['attempts']):03d}.json", receipt)
    print(
        json.dumps(
            {
                key: receipt.get(key)
                for key in (
                    "status",
                    "run_status",
                    "model_calls",
                    "tool_calls",
                    "checks",
                    "audit",
                    "failure_type",
                )
            },
            ensure_ascii=False,
        )
    )
    print(f"Sanitized local receipt: {directory / 'receipt.json'}")
    if receipt["status"] != "passed":
        raise SystemExit(1)


def collect(directory, env, address, receipt, remaining):
    server = worker = None
    try:
        subprocess.run(
            [sys.executable, "-m", "worthpilot.worker", "--migrate"],
            cwd=ROOT,
            env=env,
            check=True,
            capture_output=True,
        )
        with (directory / "api.log").open("a") as server_log:
            server = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "worthpilot.api:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    address.split(":")[2].split("/")[0],
                ],
                cwd=ROOT,
                env=env,
                stdout=server_log,
                stderr=subprocess.STDOUT,
            )
        with httpx.Client(trust_env=False, timeout=10) as client:
            for _attempt in range(100):
                try:
                    if client.get(address + "/health").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if server.poll() is not None:
                    raise RuntimeError("Acceptance API exited before startup")
                time.sleep(0.1)
            else:
                raise RuntimeError("Acceptance API startup timed out")
            capabilities = (
                client.get(address + "/capabilities").raise_for_status().json()
            )
            if capabilities["blockers"] or any(
                capabilities.get(key) != expected
                for key, expected in {
                    "agent_engine": "dag",
                    "data_mode": "live",
                    "model_mode": "live",
                }.items()
            ):
                receipt["blockers"] = capabilities["blockers"]
                raise RuntimeError("Live DAG configuration is blocked")
            session = client.post(address + "/sessions").raise_for_status().json()
            run = (
                client.post(
                    address + f"/sessions/{session['id']}/runs",
                    headers={"Idempotency-Key": "dag-acceptance-" + session["id"]},
                    json={
                        "expected_revision": 0,
                        "request": {
                            "category": "laptop",
                            "market": "SHOP_US",
                            "currency": "USD",
                            "budget": "1000",
                            "budget_basis": "item",
                            "purpose": "学习和编程",
                            "minimum_ram_gb": 16,
                            "minimum_storage_gb": 512,
                            "condition": "new",
                            "preferences": ["lower_price"],
                        },
                    },
                )
                .raise_for_status()
                .json()
            )
            receipt.update(run_id=run["id"], session_id=session["id"])
            with (directory / "worker.log").open("a") as worker_log:
                worker = subprocess.Popen(
                    [sys.executable, "-m", "worthpilot.worker", "--once"],
                    cwd=ROOT,
                    env=env,
                    stdout=worker_log,
                    stderr=subprocess.STDOUT,
                )
                worker.wait(timeout=150)
            run_url = address + f"/runs/{run['id']}"
            run = client.get(run_url).raise_for_status().json()
            evidence = client.get(run_url + "/evidence").raise_for_status().json()
            events = client.get(run_url + "/events").raise_for_status().json()
            records = (
                client.get(run_url + "/execution").raise_for_status().json()["records"]
            )
            receipt.update(
                run_status=run["status"],
                model_calls=run["model_calls"],
                tool_calls=run["tool_calls"],
                error=run["error"],
                report=run["report"],
                evidence=evidence,
                events=events,
                execution=records,
            )
            if (
                worker.returncode == 0
                and run["status"] not in {"queued", "running"}
                and (
                    type(run["model_calls"]) is int
                    and 0 <= run["model_calls"] <= remaining
                )
            ):
                receipt["accounting_complete"] = True
            checks, audit, totals = assess(run, evidence, events, records, remaining)
            receipt.update(checks=checks, audit=audit, token_usage=totals)
            if all(checks.values()):
                receipt["status"] = "passed"
    finally:
        stop(worker)
        stop(server)


if __name__ == "__main__":
    main()
