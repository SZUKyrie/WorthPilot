import asyncio

import pytest

from tests.conftest import submit_run
from worthpilot import worker
from worthpilot.persistence import MAX_RECLAIMS, NotFound, Repository
from worthpilot.pipeline import Pipeline, execute_run


class WorkerDeath(BaseException):
    pass


@pytest.fixture
def account_repository(settings):
    store = Repository(settings.database_url, owner_id="acct-1")
    yield store
    store.engine.dispose()


def test_claim_any_claims_runs_for_any_owner_with_owner_scoped_events(
    repository, account_repository, settings, shopping_request
):
    created = submit_run(account_repository, settings, shopping_request)
    assert repository.claim(30) is None
    claimed = repository.claim_any(30)
    assert claimed["id"] == created["id"]
    assert claimed["owner_id"] == "acct-1"
    assert claimed["attempts"] == 1
    assert repository.claim_any(30) is None
    assert account_repository.run(created["id"])["status"] == "running"
    kinds = [row["kind"] for row in account_repository.events(created["id"])]
    assert kinds[-1] == "running"
    with pytest.raises(NotFound):
        repository.events(created["id"])


def test_reclaim_stale_all_requeues_expired_runs_for_any_owner(
    repository, account_repository, settings, shopping_request
):
    created = submit_run(account_repository, settings, shopping_request)
    claimed = repository.claim_any(30)
    assert repository.reclaim_stale_all() == []
    assert repository.reclaim_stale_all(now="9999-01-01T00:00:00+00:00") == [created["id"]]
    requeued = account_repository.run(created["id"])
    assert requeued["status"] == "queued" and requeued["error"] is None
    assert [row["kind"] for row in account_repository.events(created["id"])][-1] == "reclaimed"
    again = repository.claim_any(30)
    assert again["attempts"] == 2 and again["claim_token"] != claimed["claim_token"]


def test_reclaim_stale_all_force_requeues_leased_runs(repository, settings, shopping_request):
    created = submit_run(repository, settings, shopping_request)
    repository.claim(30)
    assert repository.reclaim_stale_all(force=True) == [created["id"]]
    assert repository.run(created["id"])["status"] == "queued"
    assert repository.reclaim_stale_all(force=True) == []


def test_repeated_reclaims_mark_run_failed_instead_of_looping(
    repository, settings, shopping_request
):
    created = submit_run(repository, settings, shopping_request)
    for _ in range(MAX_RECLAIMS):
        assert repository.claim_any(30) is not None
        assert repository.reclaim_stale_all(force=True) == [created["id"]]
    assert repository.claim_any(30) is not None
    assert repository.reclaim_stale_all(force=True) == []
    failed = repository.run(created["id"])
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "worker_interrupted"
    assert repository.claim_any(30) is None
    events = repository.events(created["id"])
    assert sum(row["kind"] == "reclaimed" for row in events) == MAX_RECLAIMS
    assert events[-1]["kind"] == "failed"


def test_watch_owners_lists_owners_with_watches_or_pending_notifications(
    repository, account_repository
):
    assert repository.watch_owners() == []
    watch = account_repository.create_watch(
        title="Aurora 16",
        source="shop_catalog",
        source_item_id="demo-aurora-16",
        market="EBAY_US",
        currency="USD",
        url="https://example.test/items/demo-aurora-16",
        target_price="899.00",
    )
    assert repository.watch_owners() == ["acct-1"]
    account_repository.cancel_watch(watch["id"])
    assert repository.watch_owners() == []


def test_worker_schedules_watches_for_every_owner(
    repository, account_repository, settings, monkeypatch
):
    account_repository.create_watch(
        title="Aurora 16",
        source="shop_catalog",
        source_item_id="demo-aurora-16",
        market="EBAY_US",
        currency="USD",
        url="https://example.test/items/demo-aurora-16",
        target_price="899.00",
    )
    seen = []

    async def fake_scheduler(store, _settings, **kwargs):
        seen.append(store.owner_id)
        return {}

    monkeypatch.setattr(worker, "run_watch_scheduler", fake_scheduler)
    asyncio.run(worker.work(settings, once=True))
    assert seen == ["acct-1"]


def test_worker_restart_resumes_interrupted_account_run_from_checkpoint(
    repository, account_repository, settings, shopping_request, monkeypatch
):
    original_report = Pipeline.report
    crashes = []

    async def crash_once(self, state):
        if not crashes:
            crashes.append(1)
            raise WorkerDeath()
        return await original_report(self, state)

    monkeypatch.setattr(Pipeline, "report", crash_once)
    created = submit_run(account_repository, settings, shopping_request)
    claimed = account_repository.claim(settings.lease_seconds)
    with pytest.raises(WorkerDeath):
        asyncio.run(execute_run(account_repository, settings, claimed))
    crashed = account_repository.run(created["id"])
    assert crashed["status"] == "running" and crashed["report"] is None
    # The lease is still valid, but a restarted worker holds the exclusive lock and reclaims now.
    asyncio.run(worker.work(settings, once=True))
    done = account_repository.run(created["id"])
    assert done["status"] in {"succeeded", "partial"} and done["report"], done["error"]
    assert done["report"]["run_id"] == created["id"]
    assert done["tool_calls"] == crashed["tool_calls"]
    events = account_repository.events(created["id"])
    assert sum(row["kind"] == "reclaimed" for row in events) == 1
    for step in ("search", "details", "compare"):
        assert (
            sum(1 for row in events if row["kind"] == "step_started" and row["step_id"] == step)
            == 1
        )


def test_worker_restart_fails_repeatedly_crashing_run_instead_of_looping(
    repository, account_repository, settings, shopping_request, monkeypatch
):
    async def always_crash(self, state):
        raise WorkerDeath()

    monkeypatch.setattr(Pipeline, "report", always_crash)
    created = submit_run(account_repository, settings, shopping_request)
    claimed = account_repository.claim(settings.lease_seconds)
    with pytest.raises(WorkerDeath):
        asyncio.run(execute_run(account_repository, settings, claimed))
    for _ in range(MAX_RECLAIMS):
        with pytest.raises(WorkerDeath):
            asyncio.run(worker.work(settings, once=True))
    asyncio.run(worker.work(settings, once=True))
    failed = account_repository.run(created["id"])
    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "worker_interrupted"
    assert account_repository.claim(settings.lease_seconds) is None
    events = account_repository.events(created["id"])
    assert sum(row["kind"] == "reclaimed" for row in events) == MAX_RECLAIMS
    assert events[-1]["kind"] == "failed"
