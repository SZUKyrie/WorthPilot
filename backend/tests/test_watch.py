import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from worthpilot.persistence import Conflict, NotFound, Repository
from worthpilot.watch import (
    InboxChannel,
    NotificationError,
    PriceQuote,
    notification_dedupe_key,
    notification_message,
    run_scheduler,
)

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)


def create_watch(store, **overrides):
    values = {
        "title": "Laptop A",
        "source": "jd_union",
        "source_item_id": "sku-1",
        "market": "JD_CN",
        "currency": "CNY",
        "url": "https://item.jd.com/sku-1.html",
        "target_price": "8000",
    }
    values.update(overrides)
    return store.create_watch(**values)


def quote(price="7999", *, currency="CNY", source="jd_union", item="sku-1", at=NOW):
    return PriceQuote(
        price=Decimal(price),
        currency=currency,
        source=source,
        source_item_id=item,
        observed_at=at,
        url=f"https://item.jd.com/{item}.html",
        title="Laptop A",
    )


def fetcher_for(value):
    async def fetch(_watch):
        return value

    return fetch


class RecordingChannel:
    def __init__(self, failures=0):
        self.sent = []
        self.calls = 0
        self.failures = failures

    async def send(self, notification):
        self.calls += 1
        if self.failures:
            self.failures -= 1
            raise NotificationError("channel temporarily unavailable")
        self.sent.append(notification)


def tick(store, value=None, *, channel=None, now=NOW, max_attempts=3):
    return asyncio.run(
        run_scheduler(
            store,
            fetch_price=fetcher_for(value if value is not None else quote()),
            channel=channel,
            now=now,
            max_attempts=max_attempts,
        )
    )


def test_create_watch_records_target_expiry_and_status(repository):
    expires = datetime(2027, 1, 31, tzinfo=UTC)
    watch = create_watch(repository, expires_at=expires)
    assert watch["id"]
    assert watch["status"] == "active"
    assert watch["target_price"] == "8000.00"
    assert watch["expires_at"] == expires.isoformat()
    assert watch["title"] == "Laptop A"
    assert watch["url"] == "https://item.jd.com/sku-1.html"
    assert "owner_id" not in watch
    assert [row["id"] for row in repository.watches()] == [watch["id"]]
    assert repository.watch(watch["id"])["id"] == watch["id"]


def test_create_watch_rejects_invalid_input(repository):
    with pytest.raises(ValueError, match="negative"):
        create_watch(repository, target_price="-1")
    with pytest.raises(ValueError, match="http"):
        create_watch(repository, url="javascript:alert(1)")
    with pytest.raises(ValueError, match="currency"):
        create_watch(repository, currency="EUR")
    with pytest.raises(NotFound):
        create_watch(repository, session_id="missing-session")


def test_watch_pause_resume_cancel_lifecycle(repository):
    watch = create_watch(repository)
    paused = repository.pause_watch(watch["id"])
    assert paused["status"] == "paused"
    assert paused["paused_at"]
    assert repository.due_watches(NOW.isoformat()) == []
    with pytest.raises(Conflict):
        repository.pause_watch(watch["id"])
    resumed = repository.resume_watch(watch["id"])
    assert resumed["status"] == "active"
    assert len(repository.due_watches(NOW.isoformat())) == 1
    cancelled = repository.cancel_watch(watch["id"])
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancelled_at"]
    assert repository.due_watches(NOW.isoformat()) == []
    with pytest.raises(Conflict):
        repository.resume_watch(watch["id"])
    with pytest.raises(Conflict):
        repository.cancel_watch(watch["id"])
    with pytest.raises(Conflict):
        repository.pause_watch(watch["id"])


def test_update_watch_changes_target_price_and_expiry(repository):
    watch = create_watch(repository)
    future = NOW + timedelta(days=10)
    updated = repository.update_watch(watch["id"], target_price="7500", now=NOW)
    assert updated["target_price"] == "7500.00"
    assert updated["expires_at"] is None
    with_expiry = repository.update_watch(watch["id"], expires_at=future, now=NOW)
    assert with_expiry["expires_at"] == future.isoformat()
    cleared = repository.update_watch(watch["id"], expires_at=None, now=NOW)
    assert cleared["expires_at"] is None
    with pytest.raises(ValueError, match="future"):
        repository.update_watch(watch["id"], expires_at=NOW - timedelta(days=1), now=NOW)
    with pytest.raises(ValueError, match="negative"):
        repository.update_watch(watch["id"], target_price="-5", now=NOW)
    repository.cancel_watch(watch["id"])
    with pytest.raises(Conflict):
        repository.update_watch(watch["id"], target_price="7000", now=NOW)


def test_expired_watch_is_not_due_and_cannot_resume(repository):
    watch = create_watch(repository, expires_at=NOW - timedelta(hours=1))
    expired = repository.expire_watches(NOW.isoformat())
    assert expired == [watch["id"]]
    assert repository.watch(watch["id"])["status"] == "expired"
    assert repository.due_watches(NOW.isoformat()) == []
    with pytest.raises(Conflict):
        repository.resume_watch(watch["id"])
    with pytest.raises(Conflict):
        repository.update_watch(watch["id"], target_price="1")
    assert repository.expire_watches(NOW.isoformat()) == []


def test_watches_and_notifications_are_isolated_per_owner(settings):
    from worthpilot.persistence import migrate

    migrate(settings.database_url)
    owner = Repository(settings.database_url, owner_id="owner-a")
    other = Repository(settings.database_url, owner_id="owner-b")
    try:
        watch = create_watch(owner)
        tick(owner)
        assert [row["id"] for row in owner.watches()] == [watch["id"]]
        assert len(owner.notifications()) == 1
        assert other.watches() == []
        assert other.notifications() == []
        with pytest.raises(NotFound):
            other.watch(watch["id"])
        with pytest.raises(NotFound):
            other.pause_watch(watch["id"])
        with pytest.raises(NotFound):
            other.update_watch(watch["id"], target_price="1")
        assert other.due_watches(NOW.isoformat()) == []
        assert other.pending_notifications() == []
    finally:
        owner.engine.dispose()
        other.engine.dispose()


def test_notification_message_lists_facts_without_promotional_copy():
    message = notification_message(
        title="Laptop A",
        target_price=Decimal("8000"),
        current_price=Decimal("7999.50"),
        currency="CNY",
        source="jd_union",
        collected_at=NOW,
        url="https://item.jd.com/sku-1.html",
    )
    assert "Laptop A" in message
    assert "Target price: CNY 8000.00" in message
    assert "Current price: CNY 7999.50" in message
    assert "Source: jd_union" in message
    assert f"Collected at: {NOW.isoformat()}" in message
    assert "https://item.jd.com/sku-1.html" in message
    lowered = message.lower()
    for banned in (
        "!",
        "hurry",
        "limited time",
        "flash sale",
        "best deal",
        "don't miss",
        "grab",
    ):
        assert banned not in lowered
    assert notification_dedupe_key("watch-1", NOW) == "watch-1:2026-12-26"


def test_scheduler_notifies_when_price_reaches_target(repository):
    watch = create_watch(repository)
    channel = RecordingChannel()
    summary = tick(repository, quote("7999"), channel=channel)
    assert summary["checked"] == 1
    assert summary["notified"] == 1
    assert len(channel.sent) == 1
    notifications = repository.notifications()
    assert len(notifications) == 1
    row = notifications[0]
    assert row["status"] == "sent"
    assert row["attempts"] == 1
    assert row["watch_id"] == watch["id"]
    assert row["target_price"] == "8000.00"
    assert row["current_price"] == "7999.00"
    assert row["source"] == "jd_union"
    assert row["observed_at"] == NOW.isoformat()
    assert row["url"] == "https://item.jd.com/sku-1.html"
    assert "owner_id" not in row
    assert "Target price: CNY 8000.00" in row["message"]
    assert row["sent_at"]
    updated = repository.watch(watch["id"])
    assert updated["last_price"] == "7999.00"
    assert updated["last_checked_at"]
    assert updated["last_notified_at"]


def test_scheduler_skips_when_price_is_above_target(repository):
    create_watch(repository)
    channel = RecordingChannel()
    summary = tick(repository, quote("8000.01"), channel=channel)
    assert summary["notified"] == 0
    assert channel.calls == 0
    assert repository.notifications() == []
    assert repository.watch(repository.watches()[0]["id"])["last_price"] == "8000.01"


def test_scheduler_never_compares_different_currencies(repository):
    create_watch(repository)
    channel = RecordingChannel()
    summary = tick(repository, quote("1", currency="USD"), channel=channel)
    assert summary["notified"] == 0
    assert channel.calls == 0
    assert repository.notifications() == []


def test_notification_is_deduplicated_for_the_same_collection_day(repository):
    create_watch(repository)
    channel = RecordingChannel()
    assert tick(repository, quote("7999"), channel=channel)["notified"] == 1
    second = tick(repository, quote("7999", at=NOW + timedelta(hours=2)), channel=channel)
    assert second["notified"] == 0
    assert second["duplicates"] == 1
    assert channel.calls == 1
    assert len(repository.notifications()) == 1

    next_day = NOW + timedelta(days=1)
    third = tick(repository, quote("7999", at=next_day), channel=channel, now=next_day)
    assert third["notified"] == 1
    assert len(repository.notifications()) == 2


def test_failed_notification_is_retried_and_marked_failed_after_max_attempts(repository):
    create_watch(repository)
    channel = RecordingChannel(failures=99)
    first = tick(repository, channel=channel, max_attempts=2)
    assert first["failed"] == 1
    row = repository.notifications()[0]
    assert row["status"] == "pending"
    assert row["attempts"] == 1
    assert "temporarily unavailable" in row["last_error"]

    second = tick(repository, channel=channel, max_attempts=2)
    assert second["failed"] == 1
    row = repository.notifications()[0]
    assert row["status"] == "failed"
    assert row["attempts"] == 2
    assert row["sent_at"] is None

    calls_before = channel.calls
    third = tick(repository, channel=channel, max_attempts=2)
    assert channel.calls == calls_before
    assert third["failed"] == 0
    assert len(repository.notifications()) == 1


def test_failed_notification_succeeds_on_retry(repository):
    create_watch(repository)
    channel = RecordingChannel(failures=1)
    assert tick(repository, channel=channel)["failed"] == 1
    assert repository.notifications()[0]["status"] == "pending"
    assert tick(repository, channel=channel)["notified"] == 1
    row = repository.notifications()[0]
    assert row["status"] == "sent"
    assert row["attempts"] == 2
    assert row["sent_at"]
    assert len(channel.sent) == 1


def test_scheduler_expires_watches_and_skips_paused_and_cancelled(repository):
    expired = create_watch(repository, expires_at=NOW - timedelta(minutes=1))
    paused = create_watch(repository, source_item_id="sku-2")
    cancelled = create_watch(repository, source_item_id="sku-3")
    repository.pause_watch(paused["id"])
    repository.cancel_watch(cancelled["id"])
    channel = RecordingChannel()
    summary = tick(repository, channel=channel)
    assert summary["checked"] == 0
    assert summary["expired"] == 1
    assert channel.calls == 0
    assert repository.watch(expired["id"])["status"] == "expired"


def test_fetcher_error_does_not_stop_other_watches(repository):
    bad = create_watch(repository, source_item_id="sku-bad")
    create_watch(repository, source_item_id="sku-1")

    async def fetch(watch):
        if watch["id"] == bad["id"]:
            raise RuntimeError("boom")
        return quote()

    channel = RecordingChannel()
    summary = asyncio.run(run_scheduler(repository, fetch_price=fetch, channel=channel, now=NOW))
    assert summary["errors"] == 1
    assert summary["notified"] == 1
    assert len(channel.sent) == 1


def test_default_inbox_channel_is_stable(repository):
    create_watch(repository)
    summary = asyncio.run(
        run_scheduler(repository, fetch_price=fetcher_for(quote()), channel=InboxChannel(), now=NOW)
    )
    assert summary["notified"] == 1
    assert repository.notifications()[0]["channel"] == "inbox"


def test_watch_api_flow(app):
    with TestClient(app) as client:
        created = client.post(
            "/api/v1/watches",
            json={
                "title": "Laptop A",
                "source": "jd_union",
                "source_item_id": "sku-1",
                "market": "JD_CN",
                "currency": "CNY",
                "url": "https://item.jd.com/sku-1.html",
                "target_price": "8000",
                "expires_at": (NOW + timedelta(days=30)).isoformat(),
            },
        )
        assert created.status_code == 201
        watch = created.json()
        watch_id = watch["id"]
        assert watch["status"] == "active"

        listed = client.get("/api/v1/watches")
        assert listed.status_code == 200
        assert [row["id"] for row in listed.json()] == [watch_id]

        updated = client.patch(f"/api/v1/watches/{watch_id}", json={"target_price": "7500"})
        assert updated.status_code == 200
        assert updated.json()["target_price"] == "7500.00"
        cleared = client.patch(f"/api/v1/watches/{watch_id}", json={"expires_at": None})
        assert cleared.json()["expires_at"] is None
        assert client.patch(f"/api/v1/watches/{watch_id}", json={}).status_code == 422

        paused = client.post(f"/api/v1/watches/{watch_id}/pause")
        assert paused.status_code == 200
        assert paused.json()["status"] == "paused"
        resumed = client.post(f"/api/v1/watches/{watch_id}/resume")
        assert resumed.json()["status"] == "active"

        assert client.get(f"/api/v1/watches/{watch_id}/notifications").json() == []
        notifications = client.get("/api/v1/notifications")
        assert notifications.status_code == 200
        assert notifications.json() == []

        cancelled = client.post(f"/api/v1/watches/{watch_id}/cancel")
        assert cancelled.json()["status"] == "cancelled"
        assert client.post(f"/api/v1/watches/{watch_id}/resume").status_code == 409

        invalid = client.post(
            "/api/v1/watches",
            json={
                "source": "jd_union",
                "source_item_id": "sku-1",
                "market": "JD_CN",
                "currency": "EUR",
                "url": "https://item.jd.com/sku-1.html",
                "target_price": "1",
            },
        )
        assert invalid.status_code == 422
        assert client.get("/api/v1/watches/does-not-exist").status_code == 404
