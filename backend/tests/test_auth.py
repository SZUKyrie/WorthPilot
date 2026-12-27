import pytest
from fastapi.testclient import TestClient

from worthpilot.api import create_app
from worthpilot.auth import AccountStore, AuthError, normalize_email, validate_password


@pytest.fixture
def accounts(tmp_path):
    store = AccountStore(f"sqlite:///{tmp_path / 'accounts.sqlite3'}")
    store.create_schema()
    yield store
    store.close()


def test_register_stores_only_a_hash_of_password_and_token(accounts, tmp_path):
    issued = accounts.register("Buyer@Example.com", "correct-horse", display_name="Buyer")
    assert issued["token_type"] == "bearer"
    assert issued["account"]["email"] == "buyer@example.com"
    assert issued["account"]["display_name"] == "Buyer"
    assert issued["account"]["personalization_enabled"] is True
    assert "password_hash" not in issued["account"]
    assert "password_salt" not in issued["account"]
    assert issued["session"]["device_name"] == ""
    raw = (tmp_path / "accounts.sqlite3").read_bytes()
    assert b"correct-horse" not in raw
    assert issued["token"].encode() not in raw
    assert accounts.authenticate(issued["token"])["id"] == issued["account"]["id"]
    assert accounts.authenticate("not-a-token") is None


def test_register_rejects_duplicate_email_and_invalid_input(accounts):
    accounts.register("buyer@example.com", "correct-horse")
    with pytest.raises(AuthError) as taken:
        accounts.register("BUYER@example.com", "another-pass")
    assert taken.value.code == "email_taken"
    with pytest.raises(AuthError) as email:
        accounts.register("not-an-email", "correct-horse")
    assert email.value.code == "invalid_email"
    with pytest.raises(AuthError) as short:
        accounts.register("other@example.com", "short")
    assert short.value.code == "invalid_password"


def test_login_logout_and_revoked_tokens(accounts):
    first = accounts.register("buyer@example.com", "correct-horse")
    second = accounts.login("buyer@example.com", "correct-horse", device_name="phone")
    assert second["session"]["device_name"] == "phone"
    assert len(accounts.tokens(first["account"]["id"])) == 2
    with pytest.raises(AuthError) as wrong:
        accounts.login("buyer@example.com", "wrong-password")
    assert wrong.value.code == "invalid_credentials"
    with pytest.raises(AuthError) as missing:
        accounts.login("nobody@example.com", "correct-horse")
    assert missing.value.code == "invalid_credentials"

    assert accounts.logout(second["token"]) is True
    assert accounts.authenticate(second["token"]) is None
    assert accounts.authenticate(first["token"]) is not None
    assert accounts.logout(second["token"]) is False

    revoked = accounts.revoke_token(first["account"]["id"], first["session"]["id"])
    assert revoked["revoked_at"] is not None
    assert accounts.authenticate(first["token"]) is None
    with pytest.raises(AuthError) as not_found:
        accounts.revoke_token("another-owner", first["session"]["id"])
    assert not_found.value.code == "token_not_found"


def test_personalization_profile_and_delete(accounts):
    issued = accounts.register("buyer@example.com", "correct-horse")
    account_id = issued["account"]["id"]
    updated = accounts.set_personalization(account_id, False)
    assert updated["personalization_enabled"] is False
    profile = accounts.update_profile(account_id, "New Name")
    assert profile["display_name"] == "New Name"
    accounts.delete_account(account_id)
    with pytest.raises(AuthError) as missing:
        accounts.account(account_id)
    assert missing.value.code == "account_not_found"
    assert accounts.authenticate(issued["token"]) is None


def test_helpers_validate_email_and_password():
    assert normalize_email("  A@B.CO ") == "a@b.co"
    assert validate_password("12345678") == "12345678"
    with pytest.raises(AuthError):
        normalize_email("bad")
    with pytest.raises(AuthError):
        validate_password("1234567")


def test_auth_api_register_login_me_devices_and_logout(settings, repository):
    app = create_app(settings, repository)
    with TestClient(app) as client:
        registered = client.post(
            "/api/v1/auth/register",
            json={
                "email": "buyer@example.com",
                "password": "correct-horse",
                "display_name": "Buyer",
                "device_name": "laptop",
            },
        )
        assert registered.status_code == 201, registered.text
        body = registered.json()
        token = body["token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert "correct-horse" not in registered.text
        assert "password_hash" not in registered.text

        duplicate = client.post(
            "/api/v1/auth/register",
            json={"email": "buyer@example.com", "password": "correct-horse"},
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"] == "email_taken"

        bad_email = client.post(
            "/api/v1/auth/register", json={"email": "bad", "password": "correct-horse"}
        )
        assert bad_email.status_code == 422
        weak = client.post(
            "/api/v1/auth/register", json={"email": "new@example.com", "password": "short"}
        )
        assert weak.status_code == 422

        me = client.get("/api/v1/auth/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["account"]["email"] == "buyer@example.com"
        assert len(me.json()["devices"]) == 1

        anonymous = client.get("/api/v1/auth/me")
        assert anonymous.status_code == 401

        wrong = client.post(
            "/api/v1/auth/login",
            json={"email": "buyer@example.com", "password": "wrong-password"},
        )
        assert wrong.status_code == 401
        assert wrong.json()["detail"] == "invalid_credentials"

        logged_in = client.post(
            "/api/v1/auth/login",
            json={
                "email": "buyer@example.com",
                "password": "correct-horse",
                "device_name": "phone",
            },
        )
        assert logged_in.status_code == 200
        phone_headers = {"Authorization": f"Bearer {logged_in.json()['token']}"}

        devices = client.get("/api/v1/auth/devices", headers=headers).json()["devices"]
        phone = next(item for item in devices if item["device_name"] == "phone")
        revoked = client.delete(f"/api/v1/auth/devices/{phone['id']}", headers=headers)
        assert revoked.status_code == 200
        assert client.get("/api/v1/auth/me", headers=phone_headers).status_code == 401

        renamed = client.patch(
            "/api/v1/auth/profile", json={"display_name": "Renamed"}, headers=headers
        )
        assert renamed.json()["account"]["display_name"] == "Renamed"

        disabled = client.post(
            "/api/v1/auth/personalization", json={"enabled": False}, headers=headers
        )
        assert disabled.json()["account"]["personalization_enabled"] is False

        logged_out = client.post("/api/v1/auth/logout", headers=headers)
        assert logged_out.status_code == 200
        assert logged_out.json()["logged_out"] is True
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_require_auth_blocks_anonymous_requests(settings, repository):
    secured = settings.model_copy(update={"require_auth": True})
    app = create_app(secured, repository)
    with TestClient(app) as client:
        assert client.get("/api/v1/capabilities").json()["auth_required"] is True
        assert client.get("/api/v1/sessions").status_code == 401
        assert client.get("/api/v1/memories").status_code == 401
        assert client.get("/api/v1/watches").status_code == 401
        issued = client.post(
            "/api/v1/auth/register",
            json={"email": "buyer@example.com", "password": "correct-horse"},
        ).json()
        headers = {"Authorization": f"Bearer {issued['token']}"}
        assert client.get("/api/v1/sessions", headers=headers).status_code == 200
        assert client.get("/api/v1/sessions").status_code == 401
        invalid = client.get("/api/v1/sessions", headers={"Authorization": "Bearer bogus-token"})
        assert invalid.status_code == 401
        malformed = client.get("/api/v1/sessions", headers={"Authorization": "Token x"})
        assert malformed.status_code == 401
