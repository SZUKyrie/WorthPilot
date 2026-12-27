from datetime import timedelta

from langgraph.checkpoint.sqlite import SqliteSaver

from worthpilot.config import Settings
from worthpilot.domain import utcnow
from worthpilot.persistence import Repository


def purge_shop_snapshots(repository: Repository, settings: Settings) -> None:
    identifiers = repository.purge_shop_runs((utcnow() - timedelta(hours=24)).isoformat())
    checkpoint = settings.storage / "checkpoints.sqlite3"
    if identifiers and checkpoint.exists():
        with SqliteSaver.from_conn_string(str(checkpoint)) as saver:
            for identifier in identifiers:
                saver.delete_thread(identifier)
