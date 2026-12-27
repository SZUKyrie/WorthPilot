import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from sqlalchemy import (
    JSON,
    ForeignKey,
    String,
    UniqueConstraint,
    create_engine,
    delete,
    event,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from worthpilot.categories import category_blockers
from worthpilot.consent import explanation_for
from worthpilot.domain import TERMINAL, DecisionReport, Evidence, ShoppingRequest
from worthpilot.pricing import assess
from worthpilot.watch import WATCH_STATUSES, notification_dedupe_key

OWNER = "local-user"
MAX_RECLAIMS = 3


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


def utc_iso(value) -> str | None:
    if value is None:
        return None
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def money_text(value) -> str:
    amount = Decimal(str(value)).quantize(Decimal("0.01"))
    if amount < 0:
        raise ValueError("Price must not be negative")
    return f"{amount:.2f}"


_UNSET = object()


class Base(DeclarativeBase):
    pass


class Conversation(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_id: Mapped[str]
    revision: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[str]


class RequestRecord(Base):
    __tablename__ = "requests"
    session_id: Mapped[str] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSON)


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (UniqueConstraint("session_id", "idempotency_key"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[str]
    revision: Mapped[int]
    idempotency_key: Mapped[str]
    request_hash: Mapped[str]
    request: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(index=True)
    data_mode: Mapped[str]
    model_mode: Mapped[str]
    agent_engine: Mapped[str] = mapped_column(default="action_loop")
    scenario: Mapped[str]
    claim_token: Mapped[str | None]
    lease_expires_at: Mapped[str | None] = mapped_column(nullable=True)
    attempts: Mapped[int] = mapped_column(default=0)
    tool_calls: Mapped[int] = mapped_column(default=0)
    model_calls: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[str]
    updated_at: Mapped[str]
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    report: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class EvidenceRecord(Base):
    __tablename__ = "evidence"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSON)


class RunEvent(Base):
    __tablename__ = "events"
    __table_args__ = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[str]
    step_id: Mapped[str | None]
    kind: Mapped[str]
    summary: Mapped[str]
    created_at: Mapped[str]
    duration_ms: Mapped[int | None]


class ExecutionRecord(Base):
    __tablename__ = "execution_records"
    __table_args__ = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[str]
    kind: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str]


class RunAction(Base):
    __tablename__ = "run_actions"
    __table_args__ = (UniqueConstraint("run_id", "idempotency_key"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[str]
    idempotency_key: Mapped[str]
    kind: Mapped[str]
    answers: Mapped[str]
    consumed_at: Mapped[str | None] = mapped_column(nullable=True)
    created_at: Mapped[str]


class Consent(Base):
    __tablename__ = "consents"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_id: Mapped[str] = mapped_column(index=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str]
    scope: Mapped[dict] = mapped_column(JSON)
    explanation_version: Mapped[str]
    explanation: Mapped[str]
    status: Mapped[str] = mapped_column(index=True)
    choice: Mapped[str | None] = mapped_column(nullable=True)
    decision_source: Mapped[str | None] = mapped_column(nullable=True)
    created_at: Mapped[str]
    decided_at: Mapped[str | None] = mapped_column(nullable=True)
    executed_at: Mapped[str | None] = mapped_column(nullable=True)
    revoked_at: Mapped[str | None] = mapped_column(nullable=True)


class PriceObservation(Base):
    __tablename__ = "price_observations"
    __table_args__ = (
        UniqueConstraint("owner_id", "source", "source_item_id", "observed_on"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[str] = mapped_column(index=True)
    source: Mapped[str]
    source_item_id: Mapped[str]
    market: Mapped[str]
    currency: Mapped[str]
    category: Mapped[str]
    title: Mapped[str | None] = mapped_column(nullable=True)
    price: Mapped[str]
    observed_on: Mapped[str]
    observed_at: Mapped[str]
    run_id: Mapped[str | None] = mapped_column(nullable=True)


class PriceWatch(Base):
    __tablename__ = "price_watches"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_id: Mapped[str] = mapped_column(index=True)
    session_id: Mapped[str | None] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    title: Mapped[str]
    source: Mapped[str]
    source_item_id: Mapped[str]
    market: Mapped[str]
    currency: Mapped[str]
    url: Mapped[str]
    target_price: Mapped[str]
    status: Mapped[str] = mapped_column(index=True)
    created_at: Mapped[str]
    updated_at: Mapped[str]
    expires_at: Mapped[str | None] = mapped_column(nullable=True)
    paused_at: Mapped[str | None] = mapped_column(nullable=True)
    cancelled_at: Mapped[str | None] = mapped_column(nullable=True)
    last_checked_at: Mapped[str | None] = mapped_column(nullable=True)
    last_price: Mapped[str | None] = mapped_column(nullable=True)
    last_observed_at: Mapped[str | None] = mapped_column(nullable=True)
    last_notified_at: Mapped[str | None] = mapped_column(nullable=True)


class WatchNotification(Base):
    __tablename__ = "watch_notifications"
    __table_args__ = (
        UniqueConstraint("owner_id", "dedupe_key"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[str] = mapped_column(index=True)
    watch_id: Mapped[str] = mapped_column(
        ForeignKey("price_watches.id", ondelete="CASCADE"), index=True
    )
    dedupe_key: Mapped[str]
    channel: Mapped[str] = mapped_column(default="inbox")
    status: Mapped[str] = mapped_column(index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str | None] = mapped_column(nullable=True)
    title: Mapped[str]
    source: Mapped[str]
    source_item_id: Mapped[str]
    market: Mapped[str]
    currency: Mapped[str]
    target_price: Mapped[str]
    current_price: Mapped[str]
    observed_at: Mapped[str]
    url: Mapped[str]
    message: Mapped[str]
    created_at: Mapped[str]
    updated_at: Mapped[str]
    last_attempt_at: Mapped[str | None] = mapped_column(nullable=True)
    sent_at: Mapped[str | None] = mapped_column(nullable=True)


class ChatDraft(Base):
    """Partial natural-language intake state for one conversation session."""

    __tablename__ = "chat_drafts"
    session_id: Mapped[str] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True
    )
    owner_id: Mapped[str] = mapped_column(index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    awaiting: Mapped[str | None] = mapped_column(nullable=True)
    updated_at: Mapped[str]


class Conflict(Exception):
    pass


class NotFound(Exception):
    pass


class Stopped(Exception):
    pass


class BudgetExceeded(Exception):
    pass


def row_dict(row) -> dict:
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


class Repository:
    def __init__(self, database_url: str, owner_id: str = OWNER):
        self.owner_id = owner_id
        self.engine = create_engine(
            database_url, connect_args={"check_same_thread": False, "timeout": 10}
        )

        @event.listens_for(self.engine, "connect")
        def configure_sqlite(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=10000")
            connection.execute("PRAGMA journal_mode=WAL")

        self.factory = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def transaction(self):
        with self.factory() as database, database.begin():
            yield database

    def _session(self, database: Session, session_id: str) -> Conversation:
        conversation = database.get(Conversation, session_id)
        if conversation is None or conversation.owner_id != self.owner_id:
            raise NotFound()
        return conversation

    def _run(self, database: Session, run_id: str) -> Run:
        run = database.get(Run, run_id)
        if run is None or run.owner_id != self.owner_id:
            raise NotFound()
        return run

    def _event(
        self, database, run_id, kind, summary, step_id=None, duration_ms=None, owner_id=None
    ):
        database.add(
            RunEvent(
                run_id=run_id,
                owner_id=owner_id or self.owner_id,
                kind=kind,
                summary=summary,
                step_id=step_id,
                created_at=timestamp(),
                duration_ms=duration_ms,
            )
        )

    def create_session(self) -> dict:
        with self.transaction() as database:
            conversation = Conversation(
                id=str(uuid4()), owner_id=self.owner_id, revision=0, created_at=timestamp()
            )
            database.add(conversation)
            database.flush()
            return row_dict(conversation)

    def sessions(self) -> list[dict]:
        with self.transaction() as database:
            return [
                row_dict(row)
                for row in database.scalars(
                    select(Conversation)
                    .where(Conversation.owner_id == self.owner_id)
                    .order_by(Conversation.created_at.desc())
                    .limit(100)
                )
            ]

    def session(self, session_id: str) -> dict:
        with self.transaction() as database:
            result = row_dict(self._session(database, session_id))
            result["runs"] = [
                self._public_run(row)
                for row in database.scalars(
                    select(Run)
                    .where(Run.session_id == session_id, Run.owner_id == self.owner_id)
                    .order_by(Run.revision.desc())
                    .limit(100)
                )
            ]
            return result

    def delete_session(self, session_id: str) -> list[str]:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            run_ids = list(
                database.scalars(
                    select(Run.id).where(
                        Run.session_id == session_id, Run.owner_id == self.owner_id
                    )
                )
            )
            database.delete(self._session(database, session_id))
            return run_ids

    def submit(
        self,
        session_id: str,
        expected_revision: int,
        request: ShoppingRequest,
        key: str,
        data_mode: str,
        model_mode: str,
        scenario: str,
        blockers: list[str],
        agent_engine: str = "action_loop",
    ) -> dict:
        payload = request.model_dump(mode="json")
        blockers = [*blockers, *category_blockers(request.category)]
        fingerprint = hashlib.sha256(
            json.dumps(
                {"request": payload, "expected_revision": expected_revision}, sort_keys=True
            ).encode()
        ).hexdigest()
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._session(database, session_id)
            previous = database.scalar(
                select(Run).where(
                    Run.session_id == session_id,
                    Run.idempotency_key == key,
                    Run.owner_id == self.owner_id,
                )
            )
            if previous:
                if previous.request_hash != fingerprint:
                    raise Conflict("The same idempotency key cannot submit different content")
                return self._public_run(previous)
            changed = database.execute(
                update(Conversation)
                .where(
                    Conversation.id == session_id,
                    Conversation.owner_id == self.owner_id,
                    Conversation.revision == expected_revision,
                )
                .values(revision=expected_revision + 1)
            )
            if changed.rowcount != 1:
                raise Conflict("The request revision has changed; refresh before retrying")
            old_runs = database.scalars(
                select(Run).where(
                    Run.session_id == session_id,
                    Run.status.in_(["queued", "running", "waiting_for_input"]),
                )
            ).all()
            for old_run in old_runs:
                old_run.status = "cancelled"
                old_run.claim_token = None
                old_run.lease_expires_at = None
                old_run.updated_at = timestamp()
                self._consume_actions(database, old_run.id)
                self._event(
                    database,
                    old_run.id,
                    "cancelled",
                    "New revision submitted; the previous run can no longer publish results",
                )
            status = "waiting_for_input" if request.clarifications() else "queued"
            error = None
            if blockers and status == "queued":
                status = "blocked"
                error = {"code": "configuration_blocked", "message": "; ".join(blockers)}
            run = Run(
                id=str(uuid4()),
                session_id=session_id,
                owner_id=self.owner_id,
                revision=expected_revision + 1,
                idempotency_key=key,
                request_hash=fingerprint,
                request=payload,
                status=status,
                data_mode=data_mode,
                model_mode=model_mode,
                agent_engine=agent_engine,
                scenario=scenario,
                created_at=timestamp(),
                updated_at=timestamp(),
                error=error,
                report=None,
                claim_token=None,
                tool_calls=0,
                model_calls=0,
            )
            database.add(
                RequestRecord(
                    session_id=session_id,
                    revision=run.revision,
                    owner_id=self.owner_id,
                    payload=payload,
                )
            )
            database.add(run)
            database.flush()
            self._event(
                database,
                run.id,
                status,
                "Request saved; the new revision has its own budget. Execution engine: "
                + agent_engine,
            )
            return self._public_run(run)

    def _public_run(self, run: Run) -> dict:
        result = row_dict(run)
        for field in ("claim_token", "request_hash", "idempotency_key", "owner_id"):
            result.pop(field)
        result.pop("lease_expires_at", None)
        result["clarifications"] = ShoppingRequest.model_validate(run.request).clarifications()
        return result

    def run(self, run_id: str) -> dict:
        with self.transaction() as database:
            return self._public_run(self._run(database, run_id))

    def claim(self, lease_seconds: float = 30) -> dict | None:
        return self._claim(lease_seconds, owner_id=self.owner_id)

    def claim_any(self, lease_seconds: float = 30) -> dict | None:
        """Claim the oldest queued run regardless of owner (worker discovery)."""
        return self._claim(lease_seconds, owner_id=None)

    def _claim(self, lease_seconds: float, owner_id: str | None) -> dict | None:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            query = select(Run).where(Run.status == "queued")
            if owner_id is not None:
                query = query.where(Run.owner_id == owner_id)
            run = database.scalar(query.order_by(Run.created_at).limit(1))
            if run is None:
                return None
            token = str(uuid4())
            lease = (datetime.now(UTC) + timedelta(seconds=lease_seconds)).isoformat()
            result = database.execute(
                update(Run)
                .where(Run.id == run.id, Run.status == "queued")
                .values(
                    status="running",
                    claim_token=token,
                    lease_expires_at=lease,
                    attempts=Run.attempts + 1,
                    updated_at=timestamp(),
                )
            )
            if result.rowcount != 1:
                return None
            self._event(
                database,
                run.id,
                "running",
                "Independent worker has claimed execution"
                + (f" (attempt {run.attempts + 1})" if run.attempts else ""),
                owner_id=run.owner_id,
            )
            database.refresh(run)
            return row_dict(run)

    def heartbeat(self, run_id: str, token: str, lease_seconds: float = 30) -> str:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._active(database, run_id, token)
            lease = (datetime.now(UTC) + timedelta(seconds=lease_seconds)).isoformat()
            database.execute(update(Run).where(Run.id == run_id).values(lease_expires_at=lease))
            return lease

    def reclaim_stale(self, now: str | None = None) -> list[str]:
        return self._reclaim(now=now, owner_id=self.owner_id, force=False)

    def reclaim_stale_all(self, now: str | None = None, *, force: bool = False) -> list[str]:
        """Requeue interrupted running runs for every owner.

        ``force`` reclaims even runs whose lease has not expired yet; a restarted worker
        holding the exclusive execution lock uses it because no other executor is alive.
        """
        return self._reclaim(now=now, owner_id=None, force=force)

    def _reclaim(self, *, now: str | None, owner_id: str | None, force: bool) -> list[str]:
        current = now or timestamp()
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            query = select(Run).where(Run.status == "running")
            if owner_id is not None:
                query = query.where(Run.owner_id == owner_id)
            if not force:
                query = query.where(
                    or_(Run.lease_expires_at.is_(None), Run.lease_expires_at <= current)
                )
            stale = database.scalars(query).all()
            identifiers = []
            for run in stale:
                prior = database.scalar(
                    select(func.count())
                    .select_from(RunEvent)
                    .where(
                        RunEvent.run_id == run.id,
                        RunEvent.owner_id == run.owner_id,
                        RunEvent.kind == "reclaimed",
                    )
                )
                if prior >= MAX_RECLAIMS:
                    run.status = "failed"
                    run.claim_token = None
                    run.lease_expires_at = None
                    run.updated_at = timestamp()
                    run.error = {
                        "code": "worker_interrupted",
                        "message": (
                            "The worker was interrupted repeatedly; the run was not retried "
                            "automatically. Submit a new revision to continue."
                        ),
                    }
                    self._event(
                        database,
                        run.id,
                        "failed",
                        "Worker was interrupted repeatedly; automatic resume limit reached",
                        owner_id=run.owner_id,
                    )
                    continue
                run.status = "queued"
                run.claim_token = None
                run.lease_expires_at = None
                run.updated_at = timestamp()
                identifiers.append(run.id)
                self._event(
                    database,
                    run.id,
                    "reclaimed",
                    "Worker restarted; the interrupted run is requeued and resumes from its "
                    "checkpoint"
                    if force
                    else "Worker lease expired; the run is requeued and resumes from its "
                    "checkpoint",
                    owner_id=run.owner_id,
                )
            return identifiers

    def act(self, run_id: str, key: str, kind: str, answers: str = "") -> dict:
        expected = {
            "clarification_answered": "clarification_required",
            "authorization_confirmed": "user_action_required",
        }
        if kind not in expected:
            raise Conflict("Unknown run action")
        answers = answers.strip()
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            run = self._run(database, run_id)
            previous = database.scalar(
                select(RunAction).where(
                    RunAction.run_id == run_id,
                    RunAction.idempotency_key == key,
                    RunAction.owner_id == self.owner_id,
                )
            )
            if previous:
                if previous.kind != kind or previous.answers != answers:
                    raise Conflict("The same idempotency key cannot submit different content")
                return self._public_run(run)
            if (
                run.status != "waiting_for_input"
                or not run.error
                or run.error.get("code") != expected[kind]
            ):
                raise Conflict(
                    "This run is not waiting for that kind of user action; refresh before retrying"
                )
            database.add(
                RunAction(
                    run_id=run_id,
                    owner_id=self.owner_id,
                    idempotency_key=key,
                    kind=kind,
                    answers=answers,
                    consumed_at=None,
                    created_at=timestamp(),
                )
            )
            run.status = "queued"
            run.error = None
            run.claim_token = None
            run.lease_expires_at = None
            run.updated_at = timestamp()
            self._event(
                database,
                run_id,
                "queued",
                "User answered clarification; the same run will continue"
                if kind == "clarification_answered"
                else "User confirmed source authorization was updated; the same run will continue",
            )
            return self._public_run(run)

    def pending_actions(self, run_id: str) -> list[dict]:
        with self.transaction() as database:
            self._run(database, run_id)
            return [
                row_dict(row)
                for row in database.scalars(
                    select(RunAction)
                    .where(
                        RunAction.run_id == run_id,
                        RunAction.owner_id == self.owner_id,
                        RunAction.consumed_at.is_(None),
                    )
                    .order_by(RunAction.id)
                )
            ]

    def _consume_actions(self, database, run_id: str):
        database.execute(
            update(RunAction)
            .where(
                RunAction.run_id == run_id,
                RunAction.owner_id == self.owner_id,
                RunAction.consumed_at.is_(None),
            )
            .values(consumed_at=timestamp())
        )

    def _active(self, database, run_id, token) -> Run:
        try:
            run = self._run(database, run_id)
            conversation = self._session(database, run.session_id)
        except NotFound as error:
            raise Stopped() from error
        if (
            run.status != "running"
            or run.claim_token != token
            or conversation.revision != run.revision
        ):
            raise Stopped()
        return run

    def ensure_active(self, run_id: str, token: str):
        with self.transaction() as database:
            self._active(database, run_id, token)

    def record_execution(self, run_id: str, token: str, kind: str, payload: dict):
        if kind not in {"plan", "step", "review", "stop", "audit"}:
            raise ValueError("Unknown execution record kind")
        if len(json.dumps(payload, ensure_ascii=False)) > 100_000:
            raise ValueError("Execution record too large")
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._active(database, run_id, token)
            database.add(
                ExecutionRecord(
                    run_id=run_id,
                    owner_id=self.owner_id,
                    kind=kind,
                    payload=payload,
                    created_at=timestamp(),
                )
            )

    def execution(self, run_id: str) -> list[dict]:
        with self.transaction() as database:
            self._run(database, run_id)
            return [
                row_dict(row)
                for row in database.scalars(
                    select(ExecutionRecord)
                    .where(
                        ExecutionRecord.run_id == run_id,
                        ExecutionRecord.owner_id == self.owner_id,
                    )
                    .order_by(ExecutionRecord.id)
                    .limit(200)
                )
            ]

    def previous_execution(self, run_id: str) -> list[dict]:
        with self.transaction() as database:
            current = self._run(database, run_id)
            previous_id = database.scalar(
                select(Run.id)
                .where(
                    Run.session_id == current.session_id,
                    Run.owner_id == self.owner_id,
                    Run.revision < current.revision,
                    Run.agent_engine == "dag",
                )
                .order_by(Run.revision.desc())
                .limit(1)
            )
        return self.execution(previous_id) if previous_id else []

    def _consent(self, database: Session, consent_id: str) -> Consent:
        consent = database.get(Consent, consent_id)
        if consent is None or consent.owner_id != self.owner_id:
            raise NotFound()
        return consent

    @staticmethod
    def _public_consent(consent: Consent) -> dict:
        result = row_dict(consent)
        result.pop("owner_id", None)
        return result

    def request_consent(
        self, session_id: str, consent_type: str, scope: dict | None = None
    ) -> dict:
        explanation, version = explanation_for(consent_type)
        scope = scope or {}
        if len(json.dumps(scope, ensure_ascii=False)) > 10_000:
            raise ValueError("Consent scope is too large")
        with self.transaction() as database:
            self._session(database, session_id)
            consent = Consent(
                id=str(uuid4()),
                owner_id=self.owner_id,
                session_id=session_id,
                type=consent_type,
                scope=scope,
                explanation_version=version,
                explanation=explanation,
                status="pending",
                created_at=timestamp(),
            )
            database.add(consent)
            return self._public_consent(consent)

    def consent(self, consent_id: str) -> dict:
        with self.transaction() as database:
            return self._public_consent(self._consent(database, consent_id))

    def consents(self, session_id: str | None = None) -> list[dict]:
        with self.transaction() as database:
            query = select(Consent).where(Consent.owner_id == self.owner_id)
            if session_id is not None:
                self._session(database, session_id)
                query = query.where(Consent.session_id == session_id)
            return [
                self._public_consent(row)
                for row in database.scalars(
                    query.order_by(Consent.created_at.desc(), Consent.id).limit(200)
                )
            ]

    def pending_consent(self, session_id: str) -> dict | None:
        with self.transaction() as database:
            self._session(database, session_id)
            consent = database.scalar(
                select(Consent)
                .where(
                    Consent.session_id == session_id,
                    Consent.owner_id == self.owner_id,
                    Consent.status == "pending",
                )
                .order_by(Consent.created_at.desc(), Consent.id)
                .limit(1)
            )
            return self._public_consent(consent) if consent is not None else None

    def decide_consent(
        self, consent_id: str, allowed: bool, source: str = "api", choice: str | None = None
    ) -> dict:
        decision = choice or ("allow" if allowed else "deny")
        if decision not in {"allow", "deny"}:
            raise ValueError("Unknown consent choice")
        if source not in {"api", "reply"}:
            raise ValueError("Unknown consent decision source")
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            consent = self._consent(database, consent_id)
            if consent.status != "pending":
                raise Conflict("Consent is no longer pending; refresh before retrying")
            consent.status = "granted" if decision == "allow" else "denied"
            consent.choice = decision
            consent.decision_source = source
            consent.decided_at = timestamp()
            return self._public_consent(consent)

    def mark_consent_executed(self, consent_id: str) -> dict:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            consent = self._consent(database, consent_id)
            if consent.status != "granted":
                raise Conflict("Only a granted consent can be marked as executed")
            consent.executed_at = timestamp()
            return self._public_consent(consent)

    def revoke_consent(self, consent_id: str) -> dict:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            consent = self._consent(database, consent_id)
            if consent.status != "granted":
                raise Conflict("Only a granted consent can be revoked")
            if consent.executed_at is not None:
                raise Conflict("Consent was already used; it can no longer be revoked")
            consent.status = "revoked"
            consent.revoked_at = timestamp()
            return self._public_consent(consent)

    @staticmethod
    def _public_observation(row: PriceObservation) -> dict:
        result = row_dict(row)
        result.pop("owner_id", None)
        return result

    def _record_observation(
        self,
        database,
        *,
        source: str,
        source_item_id: str,
        market: str,
        currency: str,
        price,
        observed_on: str,
        observed_at: str,
        category: str,
        title: str | None,
        run_id: str | None,
    ) -> PriceObservation:
        amount = f"{Decimal(str(price)).quantize(Decimal('0.01')):.2f}"
        existing = database.scalar(
            select(PriceObservation).where(
                PriceObservation.owner_id == self.owner_id,
                PriceObservation.source == source,
                PriceObservation.source_item_id == source_item_id,
                PriceObservation.observed_on == observed_on,
            )
        )
        if existing is not None:
            if observed_at >= existing.observed_at:
                existing.price = amount
                existing.observed_at = observed_at
                existing.market = market
                existing.currency = currency
                existing.category = category
                existing.title = title or existing.title
                existing.run_id = run_id or existing.run_id
            return existing
        row = PriceObservation(
            owner_id=self.owner_id,
            source=source,
            source_item_id=source_item_id,
            market=market,
            currency=currency,
            category=category,
            title=title,
            price=amount,
            observed_on=observed_on,
            observed_at=observed_at,
            run_id=run_id,
        )
        database.add(row)
        database.flush()
        return row

    def record_price(
        self,
        *,
        source: str,
        source_item_id: str,
        market: str,
        currency: str,
        price,
        observed_at: str | None = None,
        observed_on: str | None = None,
        category: str = "laptop",
        title: str | None = None,
        run_id: str | None = None,
    ) -> dict:
        observed_at = observed_at or timestamp()
        observed_on = observed_on or observed_at[:10]
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = self._record_observation(
                database,
                source=source,
                source_item_id=source_item_id,
                market=market,
                currency=currency,
                price=price,
                observed_on=observed_on,
                observed_at=observed_at,
                category=category,
                title=title,
                run_id=run_id,
            )
            database.flush()
            return self._public_observation(row)

    def price_observations(self, source: str, source_item_id: str) -> list[dict]:
        with self.transaction() as database:
            rows = database.scalars(
                select(PriceObservation)
                .where(
                    PriceObservation.owner_id == self.owner_id,
                    PriceObservation.source == source,
                    PriceObservation.source_item_id == source_item_id,
                )
                .order_by(PriceObservation.observed_on, PriceObservation.id)
            )
            return [self._public_observation(row) for row in rows]

    def price_series(self) -> list[dict]:
        with self.transaction() as database:
            rows = list(
                database.scalars(
                    select(PriceObservation)
                    .where(PriceObservation.owner_id == self.owner_id)
                    .order_by(PriceObservation.observed_on, PriceObservation.id)
                    .limit(5000)
                )
            )
        series: dict[tuple[str, str], dict] = {}
        for row in rows:
            key = (row.source, row.source_item_id)
            item = series.setdefault(
                key,
                {
                    "source": row.source,
                    "source_item_id": row.source_item_id,
                    "title": row.title,
                    "market": row.market,
                    "currency": row.currency,
                    "category": row.category,
                    "distinct_days": 0,
                    "first_on": row.observed_on,
                    "last_on": row.observed_on,
                    "latest_price": row.price,
                    "lowest_price": row.price,
                    "highest_price": row.price,
                },
            )
            item["distinct_days"] += 1
            item["last_on"] = row.observed_on
            item["title"] = row.title or item["title"]
            item["market"] = row.market
            item["category"] = row.category
            item["latest_price"] = row.price
            item["lowest_price"] = min(item["lowest_price"], row.price)
            item["highest_price"] = max(item["highest_price"], row.price)
        return list(series.values())

    def timing(
        self,
        source: str,
        source_item_id: str,
        current_price,
        category: str | None = None,
        today=None,
    ) -> dict:
        rows = self.price_observations(source, source_item_id)
        resolved_category = category or (rows[-1]["category"] if rows else "laptop")
        return assess(
            rows, current_price=current_price, category=resolved_category, today=today
        ).model_dump(mode="json")

    @staticmethod
    def _public_watch(watch: PriceWatch) -> dict:
        result = row_dict(watch)
        result.pop("owner_id", None)
        return result

    @staticmethod
    def _public_notification(row: WatchNotification) -> dict:
        result = row_dict(row)
        result.pop("owner_id", None)
        return result

    def _watch(self, database: Session, watch_id: str) -> PriceWatch:
        watch = database.get(PriceWatch, watch_id)
        if watch is None or watch.owner_id != self.owner_id:
            raise NotFound()
        return watch

    def _notification(self, database: Session, notification_id: int) -> WatchNotification:
        row = database.get(WatchNotification, notification_id)
        if row is None or row.owner_id != self.owner_id:
            raise NotFound()
        return row

    def create_watch(
        self,
        *,
        title: str | None = None,
        source: str,
        source_item_id: str,
        market: str,
        currency: str,
        url: str,
        target_price,
        expires_at=None,
        session_id: str | None = None,
    ) -> dict:
        target = money_text(target_price)
        if currency not in {"USD", "CNY"}:
            raise ValueError("Watch currency must be USD or CNY")
        if not url.startswith(("https://", "http://")) or len(url) > 2048:
            raise ValueError("Watch link must be an http(s) URL")
        resolved_title = (title or source_item_id).strip()
        if not resolved_title:
            raise ValueError("Watch title must not be empty")
        now = timestamp()
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            if session_id is not None:
                self._session(database, session_id)
            watch = PriceWatch(
                id=str(uuid4()),
                owner_id=self.owner_id,
                session_id=session_id,
                title=resolved_title[:300],
                source=source,
                source_item_id=source_item_id,
                market=market,
                currency=currency,
                url=url,
                target_price=target,
                status="active",
                created_at=now,
                updated_at=now,
                expires_at=utc_iso(expires_at),
            )
            database.add(watch)
            database.flush()
            return self._public_watch(watch)

    def watches(self, status: str | None = None) -> list[dict]:
        with self.transaction() as database:
            query = select(PriceWatch).where(PriceWatch.owner_id == self.owner_id)
            if status is not None:
                if status not in WATCH_STATUSES:
                    raise ValueError("Unknown watch status")
                query = query.where(PriceWatch.status == status)
            return [
                self._public_watch(row)
                for row in database.scalars(
                    query.order_by(PriceWatch.created_at.desc(), PriceWatch.id).limit(200)
                )
            ]

    def watch(self, watch_id: str) -> dict:
        with self.transaction() as database:
            return self._public_watch(self._watch(database, watch_id))

    def watch_owners(self) -> list[str]:
        """Owners with active/paused watches or pending notifications (worker discovery)."""
        with self.transaction() as database:
            watches = set(
                database.scalars(
                    select(PriceWatch.owner_id)
                    .where(PriceWatch.status.in_(["active", "paused"]))
                    .distinct()
                )
            )
            pending = set(
                database.scalars(
                    select(WatchNotification.owner_id)
                    .where(WatchNotification.status == "pending")
                    .distinct()
                )
            )
            return sorted(watches | pending)

    def pause_watch(self, watch_id: str) -> dict:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            watch = self._watch(database, watch_id)
            if watch.status != "active":
                raise Conflict("Only an active watch can be paused")
            now = timestamp()
            watch.status = "paused"
            watch.paused_at = now
            watch.updated_at = now
            return self._public_watch(watch)

    def resume_watch(self, watch_id: str, now: datetime | None = None) -> dict:
        moment = now or datetime.now(UTC)
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            watch = self._watch(database, watch_id)
            if watch.status != "paused":
                raise Conflict("Only a paused watch can be resumed")
            if watch.expires_at is not None and parse_utc(watch.expires_at) <= moment:
                raise Conflict("Watch has expired")
            watch.status = "active"
            watch.paused_at = None
            watch.updated_at = timestamp()
            return self._public_watch(watch)

    def update_watch(
        self,
        watch_id: str,
        *,
        target_price=_UNSET,
        expires_at=_UNSET,
        now: datetime | None = None,
    ) -> dict:
        moment = now or datetime.now(UTC)
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            watch = self._watch(database, watch_id)
            if watch.status not in {"active", "paused"}:
                raise Conflict("Only an active or paused watch can be updated")
            if target_price is not _UNSET:
                watch.target_price = money_text(target_price)
            if expires_at is not _UNSET:
                if expires_at is None:
                    watch.expires_at = None
                else:
                    expires = utc_iso(expires_at)
                    if parse_utc(expires) <= moment:
                        raise ValueError("Expiry must be in the future")
                    watch.expires_at = expires
            watch.updated_at = timestamp()
            return self._public_watch(watch)

    def cancel_watch(self, watch_id: str) -> dict:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            watch = self._watch(database, watch_id)
            if watch.status not in {"active", "paused"}:
                raise Conflict("Only an active or paused watch can be cancelled")
            now = timestamp()
            watch.status = "cancelled"
            watch.cancelled_at = now
            watch.updated_at = now
            return self._public_watch(watch)

    def expire_watches(self, now: datetime | str | None = None) -> list[str]:
        moment = datetime.fromisoformat(now).astimezone(UTC) if isinstance(now, str) else now
        moment = moment or datetime.now(UTC)
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            rows = list(
                database.scalars(
                    select(PriceWatch).where(
                        PriceWatch.owner_id == self.owner_id,
                        PriceWatch.status.in_(["active", "paused"]),
                        PriceWatch.expires_at.is_not(None),
                    )
                )
            )
            expired = []
            for watch in rows:
                if parse_utc(watch.expires_at) <= moment:
                    watch.status = "expired"
                    watch.paused_at = None
                    watch.updated_at = moment.isoformat()
                    expired.append(watch.id)
            return expired

    def due_watches(self, now: datetime | str | None = None) -> list[dict]:
        moment = datetime.fromisoformat(now).astimezone(UTC) if isinstance(now, str) else now
        moment = moment or datetime.now(UTC)
        with self.transaction() as database:
            rows = list(
                database.scalars(
                    select(PriceWatch)
                    .where(
                        PriceWatch.owner_id == self.owner_id,
                        PriceWatch.status == "active",
                    )
                    .order_by(PriceWatch.created_at, PriceWatch.id)
                    .limit(200)
                )
            )
            return [
                self._public_watch(row)
                for row in rows
                if row.expires_at is None or parse_utc(row.expires_at) > moment
            ]

    def touch_watch(self, watch_id: str, *, price, observed_at) -> dict:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            watch = self._watch(database, watch_id)
            now = timestamp()
            watch.last_checked_at = now
            watch.last_price = money_text(price)
            watch.last_observed_at = utc_iso(observed_at)
            watch.updated_at = now
            return self._public_watch(watch)

    def open_notification(
        self,
        watch_id: str,
        *,
        current_price,
        observed_at,
        message: str,
        title: str | None = None,
        url: str | None = None,
    ) -> dict | None:
        moment = (
            datetime.fromisoformat(observed_at).astimezone(UTC)
            if isinstance(observed_at, str)
            else observed_at
        )
        key = notification_dedupe_key(watch_id, moment)
        now = timestamp()
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            watch = self._watch(database, watch_id)
            existing = database.scalar(
                select(WatchNotification).where(
                    WatchNotification.owner_id == self.owner_id,
                    WatchNotification.dedupe_key == key,
                )
            )
            if existing is not None:
                if existing.status == "pending":
                    return self._public_notification(existing)
                return None
            row = WatchNotification(
                owner_id=self.owner_id,
                watch_id=watch.id,
                dedupe_key=key,
                channel="inbox",
                status="pending",
                attempts=0,
                title=title or watch.title,
                source=watch.source,
                source_item_id=watch.source_item_id,
                market=watch.market,
                currency=watch.currency,
                target_price=watch.target_price,
                current_price=money_text(current_price),
                observed_at=moment.isoformat(),
                url=url or watch.url,
                message=message,
                created_at=now,
                updated_at=now,
            )
            database.add(row)
            database.flush()
            return self._public_notification(row)

    def notification(self, notification_id: int) -> dict:
        with self.transaction() as database:
            return self._public_notification(self._notification(database, notification_id))

    def notifications(self, watch_id: str | None = None) -> list[dict]:
        with self.transaction() as database:
            query = select(WatchNotification).where(WatchNotification.owner_id == self.owner_id)
            if watch_id is not None:
                self._watch(database, watch_id)
                query = query.where(WatchNotification.watch_id == watch_id)
            return [
                self._public_notification(row)
                for row in database.scalars(
                    query.order_by(
                        WatchNotification.created_at.desc(), WatchNotification.id.desc()
                    ).limit(200)
                )
            ]

    def pending_notifications(self) -> list[dict]:
        with self.transaction() as database:
            return [
                self._public_notification(row)
                for row in database.scalars(
                    select(WatchNotification)
                    .where(
                        WatchNotification.owner_id == self.owner_id,
                        WatchNotification.status == "pending",
                    )
                    .order_by(WatchNotification.created_at, WatchNotification.id)
                    .limit(200)
                )
            ]

    def notification_sent(self, notification_id: int) -> dict:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = self._notification(database, notification_id)
            now = timestamp()
            row.attempts += 1
            row.status = "sent"
            row.sent_at = now
            row.last_attempt_at = now
            row.updated_at = now
            watch = database.get(PriceWatch, row.watch_id)
            if watch is not None and watch.owner_id == self.owner_id:
                watch.last_notified_at = now
            return self._public_notification(row)

    def notification_failed(self, notification_id: int, error: str, max_attempts: int = 3) -> dict:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = self._notification(database, notification_id)
            now = timestamp()
            row.attempts += 1
            row.last_error = str(error)[:500]
            row.last_attempt_at = now
            row.updated_at = now
            row.status = "failed" if row.attempts >= max_attempts else "pending"
            return self._public_notification(row)

    def draft(self, session_id: str) -> dict | None:
        with self.transaction() as database:
            self._session(database, session_id)
            row = database.get(ChatDraft, session_id)
            if row is None or row.owner_id != self.owner_id:
                return None
            return {
                "session_id": row.session_id,
                "draft": row.payload,
                "awaiting": row.awaiting,
                "updated_at": row.updated_at,
            }

    def save_draft(self, session_id: str, payload: dict, awaiting: str | None) -> dict:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._session(database, session_id)
            row = database.get(ChatDraft, session_id)
            now = timestamp()
            if row is None:
                row = ChatDraft(
                    session_id=session_id,
                    owner_id=self.owner_id,
                    payload=payload,
                    awaiting=awaiting,
                    updated_at=now,
                )
                database.add(row)
            else:
                row.payload = payload
                row.awaiting = awaiting
                row.updated_at = now
            return {
                "session_id": session_id,
                "draft": payload,
                "awaiting": awaiting,
                "updated_at": now,
            }

    def clear_draft(self, session_id: str) -> None:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._session(database, session_id)
            row = database.get(ChatDraft, session_id)
            if row is not None and row.owner_id == self.owner_id:
                database.delete(row)

    def export_owner(self) -> dict:
        """Export all rows owned by this repository's owner as plain JSON data."""
        with self.transaction() as database:
            sessions = [
                row_dict(row)
                for row in database.scalars(
                    select(Conversation).where(Conversation.owner_id == self.owner_id)
                )
            ]
            runs = [
                self._public_run(row)
                for row in database.scalars(
                    select(Run).where(Run.owner_id == self.owner_id).order_by(Run.created_at)
                )
            ]
            consents = [
                self._public_consent(row)
                for row in database.scalars(
                    select(Consent).where(Consent.owner_id == self.owner_id)
                )
            ]
            observations = [
                self._public_observation(row)
                for row in database.scalars(
                    select(PriceObservation).where(PriceObservation.owner_id == self.owner_id)
                )
            ]
            watches = [
                self._public_watch(row)
                for row in database.scalars(
                    select(PriceWatch).where(PriceWatch.owner_id == self.owner_id)
                )
            ]
            notifications = [
                self._public_notification(row)
                for row in database.scalars(
                    select(WatchNotification).where(WatchNotification.owner_id == self.owner_id)
                )
            ]
        return {
            "sessions": sessions,
            "runs": runs,
            "consents": consents,
            "price_observations": observations,
            "watches": watches,
            "notifications": notifications,
        }

    def purge_owner(self) -> dict:
        """Physically remove every row owned by this repository's owner."""
        removed: dict[str, int] = {}
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            for label, model in (("sessions", Conversation), ("consents", Consent)):
                result = database.execute(delete(model).where(model.owner_id == self.owner_id))
                removed[label] = int(result.rowcount or 0)
            removed["runs"] = int(
                database.execute(delete(Run).where(Run.owner_id == self.owner_id)).rowcount or 0
            )
            removed["evidence"] = int(
                database.execute(
                    delete(EvidenceRecord).where(EvidenceRecord.owner_id == self.owner_id)
                ).rowcount
                or 0
            )
            removed["events"] = int(
                database.execute(
                    delete(RunEvent).where(RunEvent.owner_id == self.owner_id)
                ).rowcount
                or 0
            )
            removed["execution_records"] = int(
                database.execute(
                    delete(ExecutionRecord).where(ExecutionRecord.owner_id == self.owner_id)
                ).rowcount
                or 0
            )
            removed["run_actions"] = int(
                database.execute(
                    delete(RunAction).where(RunAction.owner_id == self.owner_id)
                ).rowcount
                or 0
            )
            removed["requests"] = int(
                database.execute(
                    delete(RequestRecord).where(RequestRecord.owner_id == self.owner_id)
                ).rowcount
                or 0
            )
            removed["price_observations"] = int(
                database.execute(
                    delete(PriceObservation).where(PriceObservation.owner_id == self.owner_id)
                ).rowcount
                or 0
            )
            removed["notifications"] = int(
                database.execute(
                    delete(WatchNotification).where(WatchNotification.owner_id == self.owner_id)
                ).rowcount
                or 0
            )
            removed["watches"] = int(
                database.execute(
                    delete(PriceWatch).where(PriceWatch.owner_id == self.owner_id)
                ).rowcount
                or 0
            )
            removed["drafts"] = int(
                database.execute(
                    delete(ChatDraft).where(ChatDraft.owner_id == self.owner_id)
                ).rowcount
                or 0
            )
        return removed

    def purge_shop_runs(self, cutoff: str) -> list[str]:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            identifiers = list(
                database.scalars(
                    select(Run.id)
                    .where(
                        Run.owner_id == self.owner_id,
                        Run.data_mode == "live",
                        or_(
                            Run.request["market"]
                            .as_string()
                            .in_(["SHOP_US", "JD_CN", "BESTBUY_US", "PDD_CN", "TAOBAO_CN"]),
                            Run.request["include_experiences"].as_boolean().is_(True),
                        ),
                        Run.status.in_(TERMINAL),
                        Run.updated_at < cutoff,
                    )
                    .limit(200)
                )
            )
            if identifiers:
                database.execute(delete(Run).where(Run.id.in_(identifiers)))
            return identifiers

    def reserve(self, run_id: str, token: str, kind: str, maximum: int):
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._active(database, run_id, token)
            column = Run.tool_calls if kind == "tool" else Run.model_calls
            result = database.execute(
                update(Run)
                .where(
                    Run.id == run_id,
                    Run.status == "running",
                    Run.claim_token == token,
                    column < maximum,
                )
                .values({column.key: column + 1})
            )
            if result.rowcount != 1:
                raise BudgetExceeded()

    def release(self, run_id: str, token: str, kind: str):
        """Return a reserved unit for an attempt the source refused without a read."""
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._active(database, run_id, token)
            column = Run.tool_calls if kind == "tool" else Run.model_calls
            database.execute(
                update(Run)
                .where(
                    Run.id == run_id,
                    Run.status == "running",
                    Run.claim_token == token,
                    column > 0,
                )
                .values({column.key: column - 1})
            )

    def add_event(self, run_id, token, kind, summary, step_id=None, duration_ms=None):
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._active(database, run_id, token)
            self._event(database, run_id, kind, summary, step_id, duration_ms)

    def save_evidence(self, evidence: Evidence, token: str):
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            run = self._active(database, evidence.run_id, token)
            if evidence.owner_id != self.owner_id or evidence.data_mode != run.data_mode:
                raise Conflict("Evidence scope does not match")
            if not database.get(EvidenceRecord, evidence.evidence_id):
                database.add(
                    EvidenceRecord(
                        id=evidence.evidence_id,
                        run_id=evidence.run_id,
                        owner_id=self.owner_id,
                        payload=evidence.model_dump(mode="json"),
                    )
                )

    def evidence(self, run_id: str) -> list[dict]:
        with self.transaction() as database:
            self._run(database, run_id)
            return [
                row.payload
                for row in database.scalars(
                    select(EvidenceRecord)
                    .where(
                        EvidenceRecord.run_id == run_id, EvidenceRecord.owner_id == self.owner_id
                    )
                    .order_by(EvidenceRecord.id)
                )
            ]

    def events(self, run_id: str, after: int = 0) -> list[dict]:
        with self.transaction() as database:
            self._run(database, run_id)
            return [
                row_dict(row)
                for row in database.scalars(
                    select(RunEvent)
                    .where(
                        RunEvent.run_id == run_id,
                        RunEvent.owner_id == self.owner_id,
                        RunEvent.id > after,
                    )
                    .order_by(RunEvent.id)
                    .limit(200)
                )
            ]

    def finish(
        self,
        run_id: str,
        token: str,
        status: str,
        report: DecisionReport | None = None,
        error: dict | None = None,
    ):
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            run = self._active(database, run_id, token)
            run.status = status
            run.report = report.model_dump(mode="json") if report else None
            run.error = error
            run.lease_expires_at = None
            run.updated_at = timestamp()
            if report is not None and report.data_mode == "live":
                for comparison in report.comparisons:
                    offer = comparison.candidate.offer
                    collected = comparison.collected_at.astimezone(UTC)
                    self._record_observation(
                        database,
                        source=offer.source,
                        source_item_id=offer.source_item_id,
                        market=offer.market,
                        currency=offer.currency,
                        price=offer.price,
                        observed_on=collected.date().isoformat(),
                        observed_at=collected.isoformat(),
                        category=report.request.category,
                        title=comparison.candidate.title,
                        run_id=run_id,
                    )
            self._consume_actions(database, run_id)
            self._event(
                database,
                run_id,
                status,
                error["message"]
                if error
                else "Report published; all conclusions belong to this request revision",
            )

    def cancel(self, run_id: str) -> dict:
        with self.transaction() as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            run = self._run(database, run_id)
            if run.status in {"queued", "running", "waiting_for_input"}:
                run.status = "cancelled"
                run.claim_token = None
                run.lease_expires_at = None
                run.updated_at = timestamp()
                self._consume_actions(database, run_id)
                self._event(
                    database,
                    run_id,
                    "cancelled",
                    "Cancelled by user; no new calls or late results will be published",
                )
            return self._public_run(run)


def migrate(database_url: str):
    from alembic import command
    from alembic.config import Config

    backend = Path(__file__).resolve().parents[2]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "head")
