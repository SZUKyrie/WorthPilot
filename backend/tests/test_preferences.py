import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event, inspect, text
from sqlalchemy.dialects.mysql import dialect
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateTable

from worthpilot.preference_api import create_preference_router
from worthpilot.preferences import (
    DEFAULT_PREFERENCE_DATABASE_URL,
    MAX_EXPECTED_REVISION,
    PreferenceConflict,
    PreferenceStorageError,
    PreferenceStore,
)

ENDPOINT = "/api/v1/preferences/laptop"


@pytest.fixture
def preference_store(tmp_path):
    store = PreferenceStore(f"sqlite:///{tmp_path / 'preferences.sqlite3'}", owner_id="alice")
    store.create_schema()
    yield store
    store.close()


@pytest.fixture
def preference_client(preference_store):
    application = FastAPI()
    application.include_router(create_preference_router(preference_store))
    with TestClient(application) as client:
        yield client


def test_import_has_no_engine_or_schema_side_effects(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from unittest.mock import patch; "
            "guard = patch('sqlalchemy.create_engine'); factory = guard.start(); "
            "import worthpilot.preferences; import worthpilot.preference_api; "
            "factory.assert_not_called()",
        ],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert list(tmp_path.iterdir()) == []


def test_constructor_is_lazy_and_schema_is_separate(tmp_path):
    database = tmp_path / "not-created" / "preferences.sqlite3"
    store = PreferenceStore(f"sqlite:///{database}")
    assert not database.parent.exists()
    assert DEFAULT_PREFERENCE_DATABASE_URL.endswith("/.data/preferences.sqlite3")
    assert store.owner_id == "local-user"
    try:
        store.create_schema()
        store.create_schema()
        assert inspect(store.engine).get_table_names() == ["preferences"]
        assert database.is_file()
    finally:
        store.close()


def test_initial_read_is_empty_and_does_not_save(preference_store):
    for _attempt in range(2):
        snapshot = preference_store.get()
        assert snapshot.model_dump() == {
            "category": "laptop",
            "revision": 0,
            "preferences": [],
            "updated_at": None,
        }
    with preference_store.engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM preferences")) == 0


def test_persists_across_reopen_and_returns_utc(tmp_path):
    url = f"sqlite:///{tmp_path / 'preferences.sqlite3'}"
    store = PreferenceStore(url, owner_id="alice")
    store.create_schema()
    saved = store.save(["more_ram", "lower_price"], expected_revision=0, confirmed=True)
    store.close()
    reopened = PreferenceStore(url, owner_id="alice")
    try:
        assert reopened.get() == saved
        assert saved.updated_at.utcoffset() == timedelta(0)
        assert saved.revision == 1
        assert saved.preferences == ["more_ram", "lower_price"]
    finally:
        reopened.close()


def test_owner_and_category_isolation(preference_store):
    same_url = str(preference_store.engine.url)
    other = PreferenceStore(same_url, owner_id="Alice")
    injected = PreferenceStore(same_url, owner_id="alice' OR 1=1 --")
    try:
        laptop = preference_store.save(["more_ram"], expected_revision=0, confirmed=True)
        tablet = preference_store.save(
            ["more_storage"], expected_revision=0, confirmed=True, category="tablet"
        )
        assert other.get().revision == 0
        assert injected.get().revision == 0
        other.save(["lower_price"], expected_revision=0, confirmed=True)
        injected.delete(expected_revision=0)
        assert preference_store.get() == laptop
        assert preference_store.get("tablet") == tablet
        assert other.get("tablet").revision == 0
        preference_store.delete(expected_revision=1)
        assert preference_store.get("tablet") == tablet
        assert other.get().preferences == ["lower_price"]
        with pytest.raises(AttributeError):
            preference_store.owner_id = "Alice"
    finally:
        other.close()
        injected.close()


def test_replacement_preserves_order_and_does_not_merge(preference_store):
    preference_store.save(["lower_price", "more_storage"], expected_revision=0, confirmed=True)
    replacement = preference_store.save(["more_ram"], expected_revision=1, confirmed=True)
    assert replacement.revision == 2
    assert replacement.preferences == ["more_ram"]
    replacement.preferences.append("lower_price")
    assert preference_store.get().preferences == ["more_ram"]


def test_stale_and_future_updates_leave_content_unchanged(preference_store):
    saved = preference_store.save(["more_ram"], expected_revision=0, confirmed=True)
    for revision in (0, 2, 100):
        with pytest.raises(PreferenceConflict):
            preference_store.save(["lower_price"], expected_revision=revision, confirmed=True)
        with pytest.raises(PreferenceConflict):
            preference_store.delete(expected_revision=revision)
        assert preference_store.get() == saved


def test_nonzero_revision_cannot_create_missing_record(preference_store):
    with pytest.raises(PreferenceConflict):
        preference_store.save(["more_ram"], expected_revision=1, confirmed=True)
    with pytest.raises(PreferenceConflict):
        preference_store.delete(expected_revision=1)
    assert preference_store.get().revision == 0


def test_deletion_removes_content_and_retains_tombstone_across_reopen(preference_store):
    preference_store.save(["more_storage"], expected_revision=0, confirmed=True)
    deleted = preference_store.delete(expected_revision=1)
    assert deleted.revision == 2 and deleted.preferences == []
    with preference_store.engine.connect() as connection:
        row = connection.execute(
            text("SELECT owner_id, category, revision, preferences FROM preferences")
        ).one()
    assert tuple(row) == ("alice", "laptop", 2, "[]")
    preference_store.close()
    reopened = PreferenceStore(str(preference_store.engine.url), owner_id="alice")
    try:
        assert reopened.get() == deleted
        for revision in (0, 1):
            with pytest.raises(PreferenceConflict):
                reopened.save(["lower_price"], expected_revision=revision, confirmed=True)
        restored = reopened.save(["lower_price"], expected_revision=2, confirmed=True)
        assert restored.revision == 3
        with pytest.raises(PreferenceConflict):
            reopened.delete(expected_revision=2)
        assert reopened.get() == restored
    finally:
        reopened.close()


def test_delete_empty_state_advances_revision_and_prevents_aba(preference_store):
    assert preference_store.delete(expected_revision=0).revision == 1
    assert preference_store.delete(expected_revision=1).revision == 2
    with pytest.raises(PreferenceConflict):
        preference_store.save(["more_ram"], expected_revision=0, confirmed=True)
    empty_save = preference_store.save([], expected_revision=2, confirmed=True)
    assert empty_save.revision == 3 and empty_save.preferences == []


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("second_action", ["save", "delete"])
def test_concurrent_writers_have_exactly_one_winner(preference_store, existing, second_action):
    if existing:
        preference_store.save(["more_storage"], expected_revision=0, confirmed=True)
    expected_revision = int(existing)
    barrier = Barrier(2)

    def write(action):
        store = PreferenceStore(str(preference_store.engine.url), owner_id="alice")
        try:
            barrier.wait(timeout=10)
            try:
                if action == "delete":
                    return store.delete(expected_revision=expected_revision)
                return store.save(["more_ram"], expected_revision=expected_revision, confirmed=True)
            except PreferenceConflict:
                return "conflict"
        finally:
            store.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(write, ["save", second_action]))
    assert results.count("conflict") == 1
    winner = next(result for result in results if result != "conflict")
    assert preference_store.get() == winner
    assert winner.revision == expected_revision + 1


@pytest.mark.parametrize("confirmed", [False, None, 1, "true"])
def test_store_requires_explicit_boolean_consent(preference_store, confirmed):
    with pytest.raises(ValidationError):
        preference_store.save(["more_ram"], expected_revision=0, confirmed=confirmed)
    assert preference_store.get().revision == 0


@pytest.mark.parametrize(
    "preferences",
    [
        ["lower_price", "lower_price"],
        ["lower_price", "more_ram", "more_storage", "lower_price"],
        ["more_ram' OR 1=1 --"],
        ["x" * 10_000],
        ["budget"],
        [123],
        "more_ram",
        ("more_ram",),
    ],
)
def test_store_rejects_invalid_and_oversized_preferences(preference_store, preferences):
    with pytest.raises(ValidationError):
        preference_store.save(preferences, expected_revision=0, confirmed=True)
    assert preference_store.get().revision == 0


@pytest.mark.parametrize("revision", [-1, True, "0", 0.0, MAX_EXPECTED_REVISION + 1])
def test_store_rejects_invalid_revisions(preference_store, revision):
    with pytest.raises(ValidationError):
        preference_store.save([], expected_revision=revision, confirmed=True)
    with pytest.raises(ValidationError):
        preference_store.delete(expected_revision=revision)


@pytest.mark.parametrize("category", ["", "LAPTOP", "laptop' OR 1=1 --", "x" * 33])
def test_invalid_category_cannot_read_or_write(preference_store, category):
    with pytest.raises(ValidationError):
        preference_store.get(category)
    with pytest.raises(ValidationError):
        preference_store.save([], expected_revision=0, confirmed=True, category=category)


@pytest.mark.parametrize("owner", ["", "alice ", " alice", "alice\x00", "x" * 129, None])
def test_invalid_owner_is_rejected(owner):
    with pytest.raises(ValueError, match="Invalid preference owner"):
        PreferenceStore("sqlite://", owner_id=owner)


def test_api_round_trip_and_delete_query_contract(preference_client):
    initial = preference_client.get(ENDPOINT)
    assert initial.status_code == 200
    assert initial.json() == {
        "category": "laptop",
        "revision": 0,
        "preferences": [],
        "updated_at": None,
    }
    saved = preference_client.put(
        ENDPOINT,
        json={
            "expected_revision": 0,
            "confirmed": True,
            "preferences": ["more_storage", "more_ram", "lower_price"],
        },
    )
    assert saved.status_code == 200
    assert saved.json()["preferences"] == ["more_storage", "more_ram", "lower_price"]
    assert saved.json()["revision"] == 1
    assert saved.json()["updated_at"].endswith("Z")
    assert preference_client.get(ENDPOINT).json() == saved.json()
    deleted = preference_client.delete(ENDPOINT, params={"expected_revision": 1})
    assert deleted.status_code == 200
    assert deleted.json()["revision"] == 2
    assert deleted.json()["preferences"] == []
    assert preference_client.get(ENDPOINT).json() == deleted.json()


def test_api_stale_writes_are_conflicts(preference_client):
    payload = {"expected_revision": 0, "confirmed": True, "preferences": ["more_ram"]}
    assert preference_client.put(ENDPOINT, json=payload).status_code == 200
    stale_save = preference_client.put(ENDPOINT, json=payload)
    stale_delete = preference_client.delete(ENDPOINT, params={"expected_revision": 0})
    for response in (stale_save, stale_delete):
        assert response.status_code == 409
        assert response.json() == {"detail": {"code": "preference_revision_conflict"}}
    assert preference_client.delete(ENDPOINT, params={"expected_revision": 1}).status_code == 200
    assert preference_client.put(ENDPOINT, json=payload).status_code == 409


@pytest.mark.parametrize(
    "changes",
    [
        {"confirmed": False},
        {"confirmed": 1},
        {"confirmed": "true"},
        {"confirmed": None},
        {"expected_revision": -1},
        {"expected_revision": True},
        {"expected_revision": "0"},
        {"expected_revision": 0.0},
        {"expected_revision": MAX_EXPECTED_REVISION + 1},
        {"preferences": ["lower_price", "lower_price"]},
        {"preferences": ["lower_price", "more_ram", "more_storage", "more_ram"]},
        {"preferences": ["<script>alert('injection')</script>"]},
        {"preferences": ["x" * 20_000]},
        {"preferences": "more_ram"},
        {"owner_id": "another-owner"},
        {"category": "tablet"},
        {"budget": 1000},
        {"note": "personal information is not accepted"},
    ],
)
def test_api_rejects_invalid_body_without_reflecting_input(preference_client, changes):
    payload = {"expected_revision": 0, "confirmed": True, "preferences": ["more_ram"]}
    response = preference_client.put(ENDPOINT, json={**payload, **changes})
    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "invalid_preference_request"}}
    assert preference_client.get(ENDPOINT).json()["revision"] == 0


@pytest.mark.parametrize("missing", ["confirmed", "expected_revision", "preferences"])
def test_api_requires_all_update_fields(preference_client, missing):
    payload = {"expected_revision": 0, "confirmed": True, "preferences": []}
    del payload[missing]
    assert preference_client.put(ENDPOINT, json=payload).status_code == 422


def test_api_rejects_malformed_json(preference_client):
    response = preference_client.put(
        ENDPOINT, content='{"preferences":', headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "invalid_preference_request"}}


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_owner_query_is_never_accepted(preference_client, method):
    kwargs = {}
    if method == "PUT":
        kwargs["json"] = {"expected_revision": 0, "confirmed": True, "preferences": []}
    response = preference_client.request(
        method, ENDPOINT, params={"owner_id": "another-owner", "expected_revision": 0}, **kwargs
    )
    assert response.status_code == 422
    assert preference_client.get(ENDPOINT).json()["revision"] == 0


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?expected_revision=-1",
        "?expected_revision=oops",
        "?expected_revision=0&expected_revision=1",
    ],
)
def test_delete_requires_one_valid_query_revision(preference_client, query):
    assert preference_client.delete(ENDPOINT + query).status_code == 422
    assert preference_client.get(ENDPOINT).json()["revision"] == 0


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_read_and_delete_reject_bodies(preference_client, method):
    response = preference_client.request(
        method,
        ENDPOINT,
        params={"expected_revision": 0} if method == "DELETE" else {},
        json={"owner_id": "another-owner", "expected_revision": 0},
    )
    assert response.status_code == 422


def test_api_is_laptop_only(preference_client):
    assert preference_client.get("/api/v1/preferences/tablet").status_code == 404
    assert preference_client.get("/api/preferences/laptop").status_code == 404


def test_routers_bound_to_different_owners_are_isolated(preference_store):
    other = PreferenceStore(str(preference_store.engine.url), owner_id="bob")
    first_app = FastAPI()
    second_app = FastAPI()
    first_app.include_router(create_preference_router(preference_store))
    second_app.include_router(create_preference_router(other))
    try:
        with TestClient(first_app) as first, TestClient(second_app) as second:
            first.put(
                ENDPOINT,
                json={"expected_revision": 0, "confirmed": True, "preferences": ["more_ram"]},
            )
            assert second.get(ENDPOINT).json()["revision"] == 0
            second.delete(ENDPOINT, params={"expected_revision": 0})
            assert first.get(ENDPOINT).json()["preferences"] == ["more_ram"]
    finally:
        other.close()


def test_storage_failure_has_safe_http_response(tmp_path):
    store = PreferenceStore(f"sqlite:///{tmp_path / 'no-schema.sqlite3'}")
    application = FastAPI()
    application.include_router(create_preference_router(store))
    try:
        with TestClient(application) as client:
            response = client.get(ENDPOINT)
        assert response.status_code == 503
        assert response.json() == {"detail": {"code": "preference_storage_unavailable"}}
    finally:
        store.close()


def test_close_disposes_engine(preference_store):
    disposed = []
    event.listen(preference_store.engine, "engine_disposed", lambda _engine: disposed.append(True))
    preference_store.close()
    assert disposed == [True]


@pytest.mark.parametrize(
    "url",
    [
        "mysql://user:private-password@host/db",
        "postgresql://user:private-password@host/db",
        "mysql+pymysql://user:private-password@host",
        "private-password is not a URL",
    ],
)
def test_unsupported_database_urls_do_not_leak_secrets(url):
    with pytest.raises(ValueError) as caught:
        PreferenceStore(url)
    assert "private-password" not in str(caught.value)


def test_mysql_schema_compiles_with_case_sensitive_composite_key(preference_store):
    from worthpilot.preferences import _PreferenceRecord

    ddl = str(CreateTable(_PreferenceRecord.__table__).compile(dialect=dialect()))
    assert "PRIMARY KEY (owner_id, category)" in ddl
    assert ddl.count("utf8mb4_bin") == 2
    assert "ENGINE=InnoDB" in ddl
    assert "preferences JSON NOT NULL" in ddl


def test_mysql_constructor_is_lazy_and_failures_do_not_leak_credentials(monkeypatch):
    pymysql = pytest.importorskip("pymysql", reason="Optional mysql extra is not installed")
    calls = []

    def fail_connection(*_args, **_kwargs):
        calls.append(True)
        raise pymysql.err.OperationalError(2003, "private-password must never be reflected")

    monkeypatch.setattr(pymysql, "connect", fail_connection)
    store = PreferenceStore("mysql+pymysql://user:private-password@127.0.0.1/worthpilot_test")
    try:
        assert calls == []
        with pytest.raises(PreferenceStorageError) as caught:
            store.create_schema()
        assert calls == [True]
        assert "private-password" not in str(caught.value)
    finally:
        store.close()


@pytest.mark.live
def test_mysql_opt_in_persistence_isolation_conflict_and_deletion():
    if os.getenv("WP_RUN_MYSQL_PREFERENCES_TESTS") != "1":
        pytest.skip("MySQL integration is explicit opt-in; no server is contacted by default")
    database_url = os.getenv("WP_TEST_MYSQL_PREFERENCES_URL")
    if not database_url:
        pytest.skip("A dedicated WP_TEST_MYSQL_PREFERENCES_URL is required")
    pytest.importorskip("pymysql", reason="Install the optional mysql extra")
    try:
        url = make_url(database_url)
    except Exception:
        pytest.fail("Invalid dedicated MySQL test URL", pytrace=False)
    if url.drivername != "mysql+pymysql" or not (url.database or "").endswith("_test"):
        pytest.skip("The dedicated MySQL database must use mysql+pymysql and end in _test")
    owner = f"preferences-test-{uuid4().hex}"
    store = PreferenceStore(database_url, owner_id=owner)
    other = PreferenceStore(database_url, owner_id=owner.upper())
    reopened = None
    try:
        store.create_schema()
        saved = store.save(["more_ram"], expected_revision=0, confirmed=True)
        store.save(["more_storage"], expected_revision=0, confirmed=True, category="tablet")
        assert other.get().revision == 0
        other.save(["lower_price"], expected_revision=0, confirmed=True)
        store.close()
        reopened = PreferenceStore(database_url, owner_id=owner)
        assert reopened.get() == saved
        with pytest.raises(PreferenceConflict):
            reopened.save(["lower_price"], expected_revision=0, confirmed=True)
        deleted = reopened.delete(expected_revision=1)
        assert deleted.revision == 2 and deleted.preferences == []
        assert reopened.get("tablet").preferences == ["more_storage"]
        assert other.get().preferences == ["lower_price"]
        with pytest.raises(PreferenceConflict):
            reopened.save(["more_ram"], expected_revision=0, confirmed=True)
        assert reopened.save([], expected_revision=2, confirmed=True).revision == 3
    finally:
        try:
            with store.engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM preferences WHERE owner_id IN (:owner, :other_owner)"),
                    {"owner": owner, "other_owner": owner.upper()},
                )
        finally:
            store.close()
            other.close()
            if reopened is not None:
                reopened.close()
