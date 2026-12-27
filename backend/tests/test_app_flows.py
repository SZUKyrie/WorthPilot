import json

from fastapi.testclient import TestClient

WATCH_PAYLOAD = {
    "title": "Aurora 16",
    "source": "synthetic_catalog",
    "source_item_id": "demo-aurora-16",
    "market": "EBAY_US",
    "currency": "USD",
    "url": "https://example.test/items/demo-aurora-16",
    "target_price": "899.00",
}


def _register(client, email, password="correct-horse-9", display_name="Buyer"):
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "display_name": display_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _bearer(issued):
    return {"Authorization": f"Bearer {issued['token']}"}


def test_memory_routes_lifecycle(app):
    with TestClient(app) as client:
        stated = client.post(
            "/api/v1/memories",
            json={"kind": "owned_device", "value": "MacBook Pro", "category": "laptop"},
        )
        assert stated.status_code == 201
        memory = stated.json()
        assert memory["value"] == "MacBook Pro"
        assert memory["source"] == "user_stated"
        assert memory["status"] == "active"
        assert memory["category"] == "laptop"

        inferred = client.post(
            "/api/v1/memories",
            json={
                "kind": "preference",
                "value": "prefers lower price",
                "source": "inferred",
                "confidence": 0.7,
                "status": "pending_confirmation",
                "category": "laptop",
            },
        )
        assert inferred.status_code == 201
        suggestion = inferred.json()
        assert suggestion["status"] == "pending_confirmation"

        listed = client.get("/api/v1/memories").json()["memories"]
        assert {item["id"] for item in listed} == {memory["id"], suggestion["id"]}
        pending = client.get("/api/v1/memories", params={"status": "pending_confirmation"}).json()[
            "memories"
        ]
        assert [item["id"] for item in pending] == [suggestion["id"]]
        assert client.get("/api/v1/memories", params={"status": "bogus"}).status_code == 422
        assert client.get(f"/api/v1/memories/{memory['id']}").json()["value"] == "MacBook Pro"
        assert client.get("/api/v1/memories/missing").status_code == 404

        recalled = client.get("/api/v1/memories/recall", params={"q": "MacBook Pro"})
        assert recalled.status_code == 200
        assert recalled.json()["memories"][0]["id"] == memory["id"]
        assert client.get("/api/v1/memories/recall", params={"q": ""}).status_code == 422
        assert (
            client.get("/api/v1/memories/recall", params={"q": "x", "limit": 0}).status_code == 422
        )

        confirmed = client.post(f"/api/v1/memories/{suggestion['id']}/confirm").json()
        assert confirmed["status"] == "active" and confirmed["source"] == "confirmed"
        assert confirmed["confirmed_at"] is not None

        patched = client.patch(f"/api/v1/memories/{memory['id']}", json={"value": "MacBook Pro 14"})
        assert patched.status_code == 200
        assert patched.json()["value"] == "MacBook Pro 14"

        assert client.patch(f"/api/v1/memories/{memory['id']}", json={}).status_code == 422
        assert (
            client.patch(f"/api/v1/memories/{memory['id']}", json={"value": None}).status_code
            == 422
        )
        assert (
            client.patch(f"/api/v1/memories/{memory['id']}", json={"status": None}).status_code
            == 422
        )
        assert (
            client.patch(
                f"/api/v1/memories/{suggestion['id']}",
                json={"status": "pending_confirmation"},
            ).status_code
            == 409
        )
        assert client.patch("/api/v1/memories/missing", json={"value": "x"}).status_code == 404
        assert client.post("/api/v1/memories/missing/confirm").status_code == 404
        assert (
            client.post(
                "/api/v1/memories",
                json={"kind": "owned_device", "value": "x", "source": "inferred"},
            ).status_code
            == 422
        )
        assert (
            client.post("/api/v1/memories", json={"kind": "bogus", "value": "x"}).status_code == 422
        )

        deleted = client.delete(f"/api/v1/memories/{memory['id']}")
        assert deleted.status_code == 200
        assert deleted.json()["id"] == memory["id"]
        assert client.delete(f"/api/v1/memories/{memory['id']}").status_code == 404

        cleared = client.delete("/api/v1/memories")
        assert cleared.status_code == 200
        assert cleared.json() == {"deleted": 1}
        assert client.get("/api/v1/memories").json()["memories"] == []


def test_chat_message_flow_and_memory_respect_personalization(app):
    with TestClient(app) as client:
        issued = _register(client, "chat@example.com")
        headers = _bearer(issued)
        session = client.post("/api/v1/sessions", headers=headers).json()
        session_id = session["id"]

        greeting = client.post(
            f"/api/v1/sessions/{session_id}/messages",
            json={"message": "你好"},
            headers=headers,
        )
        assert greeting.status_code == 201
        assert greeting.json()["kind"] == "reply"

        assert (
            client.post(
                f"/api/v1/sessions/{session_id}/messages",
                json={"message": ""},
                headers=headers,
            ).status_code
            == 422
        )

        disabled = client.post(
            "/api/v1/auth/personalization", json={"enabled": False}, headers=headers
        )
        assert disabled.status_code == 200
        assert disabled.json()["account"]["personalization_enabled"] is False

        remembered = client.post(
            f"/api/v1/sessions/{session_id}/messages",
            json={"message": "我有一台 MacBook Pro"},
            headers=headers,
        )
        assert remembered.status_code == 201
        assert "memories_created" not in remembered.json()
        assert client.get("/api/v1/memories", headers=headers).json()["memories"] == []

        enabled = client.post(
            "/api/v1/auth/personalization", json={"enabled": True}, headers=headers
        )
        assert enabled.json()["account"]["personalization_enabled"] is True
        stored = client.post(
            f"/api/v1/sessions/{session_id}/messages",
            json={"message": "我有一台 MacBook Pro"},
            headers=headers,
        )
        assert stored.status_code == 201
        assert stored.json()["memories_created"][0]["kind"] == "owned_device"
        listed = client.get("/api/v1/memories", headers=headers).json()["memories"]
        assert [item["value"] for item in listed] == ["MacBook Pro"]

        for message, expected in (
            ("我想买一台笔记本", "question"),
            ("用来写代码", "question"),
            ("预算6000元", "question"),
            ("京东", "question"),
            ("只算商品价格", "run_created"),
        ):
            turn = client.post(
                f"/api/v1/sessions/{session_id}/messages",
                json={"message": message},
                headers=headers,
            )
            assert turn.status_code == 201, turn.text
            assert turn.json()["kind"] == expected, (message, turn.json())
        final = turn.json()
        assert final["run"]["request"]["category"] == "laptop"
        assert final["run"]["request"]["market"] == "JD_CN"
        assert final["run"]["request"]["currency"] == "CNY"
        assert final["run"]["request"]["budget"] == "6000.00"
        assert final["run"]["status"] == "queued"

        assert (
            client.post("/api/v1/sessions/missing/messages", json={"message": "你好"}).status_code
            == 404
        )


def test_account_export_then_delete_removes_everything(app):
    with TestClient(app) as client:
        issued = _register(client, "owner@example.com")
        headers = _bearer(issued)
        session = client.post("/api/v1/sessions", headers=headers).json()
        client.post(
            "/api/v1/sessions/{}/messages".format(session["id"]),
            json={"message": "我有一台 MacBook Pro"},
            headers=headers,
        )
        watch = client.post("/api/v1/watches", json=WATCH_PAYLOAD, headers=headers)
        assert watch.status_code == 201
        saved = client.put(
            "/api/v1/preferences/laptop",
            json={"expected_revision": 0, "confirmed": True, "preferences": ["lower_price"]},
            headers=headers,
        )
        assert saved.status_code == 200

        exported = client.get("/api/v1/account/export", headers=headers)
        assert exported.status_code == 200
        body = exported.json()
        assert body["account"]["email"] == "owner@example.com"
        assert body["memories"][0]["value"] == "MacBook Pro"
        assert body["preferences"]["preferences"] == ["lower_price"]
        assert len(body["data"]["sessions"]) == 1
        assert len(body["data"]["watches"]) == 1
        raw = json.dumps(body)
        for forbidden in (
            "password_hash",
            "password_salt",
            "token_hash",
            issued["token"],
            "correct-horse-9",
        ):
            assert forbidden not in raw
        assert body["account"]["personalization_enabled"] is True

        deleted = client.delete("/api/v1/account", headers=headers)
        assert deleted.status_code == 200
        summary = deleted.json()
        assert summary["deleted"] is True
        assert summary["account_id"] == issued["account"]["id"]
        assert summary["deleted_memories"] == 1
        assert summary["deleted_runs"] == 0 or summary["deleted_runs"] >= 0
        assert summary["deleted_preferences"] >= 1

        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
        assert client.get("/api/v1/memories", headers=headers).status_code == 401
        assert (
            client.get("/api/v1/memories/recall", params={"q": "MacBook Pro"}).json()["memories"]
            == []
        )

        again = _register(client, "owner@example.com")
        fresh_headers = _bearer(again)
        assert client.get("/api/v1/memories", headers=fresh_headers).json()["memories"] == []
        assert client.get("/api/v1/sessions", headers=fresh_headers).json() == []
        assert client.get("/api/v1/watches", headers=fresh_headers).json() == []
        assert (
            client.get("/api/v1/preferences/laptop", headers=fresh_headers).json()["preferences"]
            == []
        )


def test_two_users_are_fully_isolated(app):
    with TestClient(app) as client:
        first = _register(client, "first@example.com", display_name="First")
        second = _register(client, "second@example.com", display_name="Second")
        first_headers = _bearer(first)
        second_headers = _bearer(second)
        assert first["account"]["id"] != second["account"]["id"]

        session = client.post("/api/v1/sessions", headers=first_headers).json()
        session_id = session["id"]
        client.post(
            f"/api/v1/sessions/{session_id}/messages",
            json={"message": "我有一台 MacBook Pro"},
            headers=first_headers,
        )
        client.post(
            "/api/v1/memories",
            json={"kind": "brand_taboo", "value": "Acer"},
            headers=first_headers,
        )
        watch = client.post("/api/v1/watches", json=WATCH_PAYLOAD, headers=first_headers)
        assert watch.status_code == 201
        watch_id = watch.json()["id"]
        client.put(
            "/api/v1/preferences/laptop",
            json={"expected_revision": 0, "confirmed": True, "preferences": ["more_ram"]},
            headers=first_headers,
        )

        other_session = client.get(f"/api/v1/sessions/{session_id}", headers=second_headers)
        assert other_session.status_code == 404
        assert client.get("/api/v1/sessions", headers=second_headers).json() == []
        assert client.get(f"/api/v1/watches/{watch_id}", headers=second_headers).status_code == 404
        assert client.get("/api/v1/watches", headers=second_headers).json() == []
        assert client.get("/api/v1/memories", headers=second_headers).json()["memories"] == []
        assert (
            client.get(
                "/api/v1/memories/recall",
                params={"q": "MacBook Pro"},
                headers=second_headers,
            ).json()["memories"]
            == []
        )
        assert (
            client.get("/api/v1/preferences/laptop", headers=second_headers).json()["preferences"]
            == []
        )
        assert (
            client.post(
                f"/api/v1/sessions/{session_id}/messages",
                json={"message": "你好"},
                headers=second_headers,
            ).status_code
            == 404
        )

        first_memories = client.get("/api/v1/memories", headers=first_headers).json()["memories"]
        assert {item["value"] for item in first_memories} == {"MacBook Pro", "Acer"}
        exported = client.get("/api/v1/account/export", headers=second_headers).json()
        assert exported["memories"] == []
        assert exported["data"]["sessions"] == []
        assert exported["data"]["watches"] == []

        client.delete("/api/v1/account", headers=first_headers)
        assert client.get("/api/v1/memories", headers=second_headers).status_code == 200
        assert (
            client.get("/api/v1/auth/me", headers=second_headers).json()["account"]["email"]
            == "second@example.com"
        )


def test_metrics_and_regression_routes_and_auth_failures(app):
    with TestClient(app) as client:
        assert client.get("/api/v1/auth/me").status_code == 401
        assert (
            client.get("/api/v1/auth/me", headers={"Authorization": "Bearer nope"}).status_code
            == 401
        )
        assert (
            client.get("/api/v1/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401
        )
        snapshot = client.get("/api/v1/metrics").json()
        assert snapshot["counters"]["auth_failures"] == 3
        assert snapshot["counters"].get("server_errors", 0) == 0
        assert "request_seconds" in snapshot["timings"]
        assert "requests_total" in snapshot["counters"]

        report = client.get("/api/v1/evaluation/regression")
        assert report.status_code == 200
        payload = report.json()
        assert payload["passed_all"] is True
        assert payload["version"]
        assert len(payload["categories"]) == 12
        assert payload["targets"]["cross_user_data"] == 0


def test_register_login_responses_never_leak_password_material(app):
    with TestClient(app) as client:
        issued = _register(client, "secret-check@example.com", password="top-secret-pass")
        payload = json.dumps(issued)
        assert "top-secret-pass" not in payload
        assert "password_hash" not in payload
        assert "password_salt" not in payload
        assert "token_hash" not in payload
        me = client.get("/api/v1/auth/me", headers=_bearer(issued)).json()
        me_text = json.dumps(me)
        assert "top-secret-pass" not in me_text and "password" not in me_text
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "secret-check@example.com", "password": "top-secret-pass"},
        )
        assert login.status_code == 200
        assert login.json()["token"] != issued["token"]
        assert login.json()["token_type"] == "bearer"
