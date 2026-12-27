import json

from fastapi.testclient import TestClient

from worthpilot.pipeline import execute_run


def create_run(client, shopping_request, session_id=None, revision=0, key="test-idempotency-0001"):
    session_id = session_id or client.post("/api/v1/sessions").json()["id"]
    return client.post(
        f"/api/v1/sessions/{session_id}/runs",
        json={"expected_revision": revision, "request": shopping_request.model_dump(mode="json")},
        headers={"Idempotency-Key": key},
    )


async def test_api_to_worker_to_report_and_sse_cursor(app, repository, settings, shopping_request):
    with TestClient(app) as client:
        response = create_run(client, shopping_request)
        assert response.status_code == 201
        run = response.json()
        assert client.get(f"/api/v1/runs/{run['id']}/report").status_code == 409
        await execute_run(repository, settings, repository.claim())
        assert client.get(f"/api/v1/runs/{run['id']}/report").json()["recommended_ids"]
        events = client.get(f"/api/v1/runs/{run['id']}/events").json()
        cursor = events[4]["id"]
        stream = client.get(
            f"/api/v1/runs/{run['id']}/stream?after=0", headers={"Last-Event-ID": str(cursor)}
        )
        identifiers = [
            int(line[4:]) for line in stream.text.splitlines() if line.startswith("id: ")
        ]
        assert identifiers == [event["id"] for event in events if event["id"] > cursor]
        assert len(identifiers) == len(set(identifiers))
        assert (
            client.get(
                f"/api/v1/runs/{run['id']}/stream", headers={"Last-Event-ID": "bad"}
            ).status_code
            == 422
        )
        assert client.get(f"/api/v1/runs/{run['id']}/plan").json()["kind"] == "fixed_m1"
        assert client.delete(f"/api/v1/sessions/{run['session_id']}").status_code == 204
        assert client.get(f"/api/v1/runs/{run['id']}").status_code == 404
        assert client.get(f"/api/v1/runs/{run['id']}/evidence").status_code == 404


def test_missing_critical_requirements_wait_without_running(app, shopping_request):
    with TestClient(app) as client:
        request = shopping_request.model_copy(update={"currency": None, "market": None})
        result = create_run(client, request).json()
        assert result["status"] == "waiting_for_input"
        assert len(result["clarifications"]) == 2
        assert app.state.repository.claim() is None
        replacement = create_run(
            client, shopping_request, result["session_id"], revision=1, key="clarified-request-key"
        ).json()
        assert replacement["status"] == "queued" and replacement["revision"] == 2
        assert client.get(f"/api/v1/runs/{result['id']}").json()["status"] == "cancelled"


def test_duplicate_cancel_and_stale_revision(app, shopping_request):
    with TestClient(app) as client:
        result = create_run(client, shopping_request).json()
        assert (
            create_run(client, shopping_request, result["session_id"]).json()["id"] == result["id"]
        )
        assert (
            create_run(
                client, shopping_request, result["session_id"], key="stale-other-key"
            ).status_code
            == 409
        )
        for _attempt in range(2):
            assert (
                client.post(f"/api/v1/runs/{result['id']}/cancel").json()["status"] == "cancelled"
            )
        assert app.state.repository.claim() is None


def test_local_boundary_size_and_secret_redaction(app, shopping_request):
    with TestClient(app) as client:
        assert (
            client.post("/api/v1/sessions", headers={"Origin": "https://evil.invalid"}).status_code
            == 403
        )
        assert (
            client.get("/api/v1/capabilities", headers={"Host": "evil.invalid"}).status_code == 400
        )
        assert client.post("/api/v1/sessions", content="x" * 17000).status_code == 413
        public = client.get("/api/v1/capabilities").json()
        assert public["data_mode"] == "demo" and public["model_mode"] == "scripted"
        assert "api_key" not in json.dumps(public)
        assert "access_token" not in json.dumps(public)
        session = client.post("/api/v1/sessions").json()
        response = client.post(
            f"/api/v1/sessions/{session['id']}/runs",
            json={
                "expected_revision": 0,
                "request": {
                    **shopping_request.model_dump(mode="json"),
                    "owner_id": "private-token",
                },
            },
            headers={"Idempotency-Key": "invalid-field-key"},
        )
        assert response.status_code == 422
        assert "private-token" not in response.text


def test_missing_live_credentials_are_persisted_as_blocked(repository, settings, shopping_request):
    from worthpilot.api import create_app

    configuration = settings.model_copy(update={"data_mode": "live", "model_mode": "live"})
    with TestClient(create_app(configuration, repository)) as client:
        run = create_run(client, shopping_request).json()
        assert run["status"] == "blocked"
        assert run["data_mode"] == "live" and run["model_mode"] == "live"
        assert run["tool_calls"] == 0
        assert repository.claim() is None
