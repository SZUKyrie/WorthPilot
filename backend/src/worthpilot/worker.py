import argparse
import asyncio
import fcntl
import time

from worthpilot.config import Settings
from worthpilot.persistence import Repository, migrate
from worthpilot.pipeline import execute_run
from worthpilot.retention import purge_shop_snapshots
from worthpilot.watch import run_watch_scheduler


async def work(settings: Settings, once: bool = False):
    settings.storage.mkdir(parents=True, exist_ok=True)
    with (settings.storage / "worker.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise SystemExit(
                "Only one local worker is allowed; another process holds the execution lock"
            ) from error
        repository = Repository(settings.database_url)
        repositories: dict[str, Repository] = {}
        memory_stores: dict[str, object] = {}

        def repository_for(owner_id: str) -> Repository:
            if owner_id == repository.owner_id:
                return repository
            if owner_id not in repositories:
                repositories[owner_id] = Repository(settings.database_url, owner_id=owner_id)
            return repositories[owner_id]

        def memory_for(owner_id: str):
            if owner_id not in memory_stores:
                from worthpilot.memory import MemoryStore

                memory_stores[owner_id] = MemoryStore(
                    f"sqlite:///{settings.storage / 'memory.sqlite3'}", owner_id=owner_id
                )
            return memory_stores[owner_id]

        async def run_watches():
            owners = await asyncio.to_thread(repository.watch_owners)
            for owner_id in owners:
                await run_watch_scheduler(repository_for(owner_id), settings)

        try:
            # This worker holds the exclusive execution lock, so any running run was left
            # behind by an interrupted worker and can be requeued without waiting for its lease.
            await asyncio.to_thread(repository.reclaim_stale_all, force=True)
            last_purge = 0.0
            last_reclaim = time.monotonic()
            last_watches = float("-inf")
            while True:
                if time.monotonic() - last_purge >= 60:
                    await asyncio.to_thread(purge_shop_snapshots, repository, settings)
                    last_purge = time.monotonic()
                if time.monotonic() - last_reclaim >= settings.lease_seconds:
                    await asyncio.to_thread(repository.reclaim_stale_all)
                    last_reclaim = time.monotonic()
                if time.monotonic() - last_watches >= settings.watch_interval_seconds:
                    await run_watches()
                    last_watches = time.monotonic()
                run = await asyncio.to_thread(repository.claim_any, settings.lease_seconds)
                if run:
                    owner_id = run.get("owner_id", repository.owner_id)
                    run_repository = repository_for(owner_id)
                    try:
                        memory = memory_for(owner_id)
                    except Exception:
                        memory = None
                    await execute_run(run_repository, settings, run, memory_store=memory)
                elif once:
                    return
                else:
                    await asyncio.sleep(0.3)
                if once:
                    return
        finally:
            for store in memory_stores.values():
                store.close()
            for extra in repositories.values():
                extra.engine.dispose()
            repository.engine.dispose()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--migrate", action="store_true")
    arguments = parser.parse_args()
    settings = Settings()
    settings.storage.mkdir(parents=True, exist_ok=True)
    if arguments.migrate:
        migrate(settings.database_url)
        print("Business database migration complete.")
        return
    try:
        asyncio.run(work(settings, arguments.once))
    except KeyboardInterrupt:
        print(
            "Worker stopped. A run still leased is reclaimed after its lease expires "
            "and resumes from its last checkpoint."
        )


if __name__ == "__main__":
    main()
