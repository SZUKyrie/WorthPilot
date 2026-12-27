import argparse
import json
import os
import socket
import subprocess
import sys
import time

import httpx

from worthpilot.config import ROOT
from worthpilot.domain import utcnow


def available_port():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return server.getsockname()[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-model-requests", type=int, choices=[4], required=True)
    arguments = parser.parse_args()
    directory = ROOT / ".data" / "live-acceptance"
    directory.mkdir(parents=True, exist_ok=True)
    ledger_path = directory / "authorization.json"
    ledger = (
        json.loads(ledger_path.read_text())
        if ledger_path.exists()
        else {"attempts": []}
    )
    spent = sum(attempt["reserved_calls"] for attempt in ledger["attempts"])
    remaining = arguments.allow_model_requests - spent
    if remaining <= 0:
        raise SystemExit(
            "This acceptance authorization is exhausted; no new model request made"
        )
    attempt = {
        "started_at": utcnow().isoformat(),
        "reserved_calls": remaining,
        "status": "running",
    }
    ledger["attempts"].append(attempt)
    ledger_path.write_text(json.dumps(ledger, indent=2) + "\n")
    env = {
        **os.environ,
        "WP_DATA_DIR": str(directory),
        "WP_DATA_MODE": "live",
        "WP_MODEL_MODE": "live",
        "WP_AGENT_ENGINE": "action_loop",
        "WP_LIVE_SOURCE": "shop",
        "WP_ALLOW_SHOP_CALLS": "true",
        "WP_ALLOW_MODEL_CALLS": "true",
        "WP_MAX_MODEL_CALLS": str(remaining),
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }
    port = available_port()
    address = f"http://127.0.0.1:{port}/api/v1"
    receipt = {
        "started_at": attempt["started_at"],
        "status": "failed",
        "data_mode": "live",
        "model_mode": "live",
        "source": "shop_catalog",
    }
    server = None
    worker = None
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
                    str(port),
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
                capabilities = (
                    client.get(address + "/capabilities").raise_for_status().json()
                )
                if capabilities["blockers"]:
                    receipt["blockers"] = capabilities["blockers"]
                    attempt["reserved_calls"] = 0
                    raise RuntimeError("Live configuration is blocked")
                session = client.post(address + "/sessions").raise_for_status().json()
                response = client.post(
                    address + f"/sessions/{session['id']}/runs",
                    headers={"Idempotency-Key": "live-acceptance-" + session["id"]},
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
                run = response.raise_for_status().json()
                receipt["run_id"], receipt["session_id"] = run["id"], session["id"]
                with (directory / "worker.log").open("a") as worker_log:
                    worker = subprocess.Popen(
                        [sys.executable, "-m", "worthpilot.worker", "--once"],
                        cwd=ROOT,
                        env=env,
                        stdout=worker_log,
                        stderr=subprocess.STDOUT,
                    )
                    worker.wait(timeout=140)
                run = (
                    client.get(address + f"/runs/{run['id']}").raise_for_status().json()
                )
                evidence = (
                    client.get(address + f"/runs/{run['id']}/evidence")
                    .raise_for_status()
                    .json()
                )
                events = (
                    client.get(address + f"/runs/{run['id']}/events")
                    .raise_for_status()
                    .json()
                )
                attempt["reserved_calls"] = run["model_calls"]
                receipt.update(
                    {
                        "run_status": run["status"],
                        "model_calls": run["model_calls"],
                        "tool_calls": run["tool_calls"],
                        "error": run["error"],
                        "report": run["report"],
                        "evidence": evidence,
                        "events": events,
                    }
                )
                genuine = evidence and all(
                    item["source_kind"] == "shop_public_catalog"
                    and item["data_mode"] == "live"
                    for item in evidence
                )
                usage = [event for event in events if event["kind"] == "model_usage"]
                if (
                    run["status"] in {"succeeded", "partial"}
                    and genuine
                    and usage
                    and run["report"]
                ):
                    receipt["status"] = "passed"
    except Exception as error:
        receipt["failure_type"] = type(error).__name__
    finally:
        for process in (worker, server):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        attempt["status"] = receipt["status"]
        ledger_path.write_text(json.dumps(ledger, indent=2) + "\n")
        receipt["finished_at"] = utcnow().isoformat()
        (directory / "receipt.json").write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"
        )
    public = {
        key: receipt[key]
        for key in ("status", "run_status", "model_calls", "tool_calls", "error")
        if key in receipt
    }
    print(json.dumps(public, ensure_ascii=False))
    print(f"Sanitized local receipt: {directory / 'receipt.json'}")
    if receipt["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
