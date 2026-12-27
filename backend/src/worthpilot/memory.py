"""Long-term memory store and rules (PRD F9).

Rules enforced here:
- only durable facts (owned devices, brand taboos, long-term use, preferences) are
  candidates for long-term memory;
- temporary budgets and one-off shopping requests are never stored;
- inferred preferences carry their source and a confidence below 1 and wait for
  explicit user confirmation before they become active;
- the database is authoritative; recall is a lexical scan over active rows only;
- rows are owner-scoped and a deleted row is physically removed, so deleted data
  cannot be recalled through any product path.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Float, String, create_engine, delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from worthpilot.intake import extract, lexicon, parse_budget
from worthpilot.persistence import Conflict, NotFound

MEMORY_KINDS = ("owned_device", "brand_taboo", "long_term_use", "preference")
MEMORY_SOURCES = ("user_stated", "inferred", "confirmed")
MEMORY_STATUSES = ("active", "pending_confirmation")
INFERRED_CONFIDENCE = 0.7
MAX_VALUE_LENGTH = 200
MAX_MEMORIES_PER_OWNER = 200
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_WORD = re.compile(r"[a-z0-9]{2,}")
_DEFAULT_STRIP = " "


def _now() -> str:
    return datetime.now(UTC).isoformat()


class _MemoryBase(DeclarativeBase):
    pass


class MemoryRecord(_MemoryBase):
    __tablename__ = "memories"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_id: Mapped[str] = mapped_column(String, index=True)
    kind: Mapped[str] = mapped_column(String, index=True)
    key: Mapped[str] = mapped_column(String)
    value: Mapped[str] = mapped_column(String)
    source: Mapped[str] = mapped_column(String)
    confidence: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String, index=True)
    category: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)
    confirmed_at: Mapped[str | None] = mapped_column(String, nullable=True)


def _clean(value: str) -> str:
    strip_chars = lexicon().get("memory", {}).get("strip_chars", _DEFAULT_STRIP)
    return " ".join(value.split())[:MAX_VALUE_LENGTH].strip(strip_chars)


def _contains(text: str, terms: list[str]) -> bool:
    return any(term.lower() in text for term in terms)


def kind_label(kind: str) -> str:
    words = lexicon().get("memory", {})
    if kind == "preference":
        return "Preference"
    spec = words.get("kinds", {}).get(kind, {})
    return spec.get("label", kind.replace("_", " ").title())


def extract_candidates(message: str) -> list[dict]:
    """Return durable-memory candidates for a user message.

    Budgets and one-off requests return no candidates. Prompt-injection style
    text is ignored rather than stored.
    """
    text = message.strip()
    lowered = text.lower()
    if not text:
        return []
    words = lexicon().get("memory", {})
    if _contains(lowered, words.get("recall", {}).get("ignore_terms", [])):
        return []
    has_long_term = _contains(lowered, words.get("long_term_markers", []))
    if _contains(lowered, words.get("short_lived_markers", [])) and not has_long_term:
        return []
    budget, _currency = parse_budget(lowered)
    if budget is not None and not has_long_term:
        return []

    candidates: list[dict] = []
    for kind, spec in words.get("kinds", {}).items():
        for pattern in spec.get("patterns", []):
            match = re.search(pattern, text, re.IGNORECASE)
            if not match:
                continue
            value = _clean(match.group(1))
            if len(value) < 2:
                continue
            candidates.append(
                {
                    "kind": kind,
                    "key": value.lower(),
                    "value": value,
                    "source": spec.get("source", "user_stated"),
                    "confidence": float(spec.get("confidence", 1.0)),
                    "status": "active",
                }
            )
            break

    preferences = extract(text).preferences
    hint_terms = words.get("preference_hint_terms", [])
    if preferences and (has_long_term or _contains(lowered, hint_terms)):
        for preference in preferences:
            candidates.append(
                {
                    "kind": "preference",
                    "key": preference,
                    "value": preference.replace("_", " "),
                    "source": "inferred",
                    "confidence": INFERRED_CONFIDENCE,
                    "status": "pending_confirmation",
                }
            )
    return candidates


def _tokens(text: str) -> set[str]:
    lowered = text.lower()
    tokens = set(_ASCII_WORD.findall(lowered))
    for run in _CJK.findall(lowered):
        if len(run) == 1:
            continue
        tokens.update(run[index : index + 2] for index in range(len(run) - 1))
    return tokens


class MemoryStore:
    def __init__(self, database_url: str, owner_id: str):
        try:
            url = make_url(database_url)
        except Exception:
            raise ValueError("Invalid memory database URL") from None
        if url.get_backend_name() != "sqlite":
            raise ValueError("Memory storage requires a SQLite URL")
        if url.database and url.database != ":memory:":
            from pathlib import Path

            Path(url.database).parent.mkdir(parents=True, exist_ok=True)
        self._owner_id = owner_id
        self.engine = create_engine(url, connect_args={"check_same_thread": False})
        self.factory = sessionmaker(self.engine, expire_on_commit=False)
        self.create_schema()

    @property
    def owner_id(self) -> str:
        return self._owner_id

    def create_schema(self) -> None:
        _MemoryBase.metadata.create_all(self.engine)

    def close(self) -> None:
        self.engine.dispose()

    @staticmethod
    def _public(row: MemoryRecord) -> dict:
        return {
            "id": row.id,
            "kind": row.kind,
            "label": kind_label(row.kind),
            "key": row.key,
            "value": row.value,
            "source": row.source,
            "confidence": round(float(row.confidence), 2),
            "status": row.status,
            "category": row.category,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "confirmed_at": row.confirmed_at,
        }

    def _row(self, database, memory_id: str) -> MemoryRecord:
        row = database.get(MemoryRecord, memory_id)
        if row is None or row.owner_id != self._owner_id:
            raise NotFound()
        return row

    def list(self, status: str | None = None) -> list[dict]:
        if status is not None and status not in MEMORY_STATUSES:
            raise ValueError("Unknown memory status")
        with self.factory() as database:
            query = select(MemoryRecord).where(MemoryRecord.owner_id == self._owner_id)
            if status is not None:
                query = query.where(MemoryRecord.status == status)
            rows = database.scalars(
                query.order_by(MemoryRecord.updated_at.desc(), MemoryRecord.id).limit(
                    MAX_MEMORIES_PER_OWNER
                )
            )
            return [self._public(row) for row in rows]

    def get(self, memory_id: str) -> dict:
        with self.factory() as database:
            return self._public(self._row(database, memory_id))

    def remember_message(self, message: str, category: str | None = None) -> list[dict]:
        candidates = extract_candidates(message)
        if not candidates:
            return []
        saved: list[dict] = []
        with self.factory() as database, database.begin():
            for candidate in candidates:
                existing = database.scalar(
                    select(MemoryRecord).where(
                        MemoryRecord.owner_id == self._owner_id,
                        MemoryRecord.kind == candidate["kind"],
                        MemoryRecord.key == candidate["key"],
                    )
                )
                if existing is not None:
                    if existing.status == "active" and existing.source != "inferred":
                        continue
                    existing.value = candidate["value"]
                    existing.source = candidate["source"]
                    existing.confidence = candidate["confidence"]
                    existing.status = candidate["status"]
                    existing.updated_at = _now()
                    saved.append(self._public(existing))
                    continue
                count = (
                    database.query(MemoryRecord)
                    .filter(MemoryRecord.owner_id == self._owner_id)
                    .count()
                )
                if count >= MAX_MEMORIES_PER_OWNER:
                    continue
                row = MemoryRecord(
                    id=str(uuid4()),
                    owner_id=self._owner_id,
                    kind=candidate["kind"],
                    key=candidate["key"],
                    value=candidate["value"],
                    source=candidate["source"],
                    confidence=candidate["confidence"],
                    status=candidate["status"],
                    category=category,
                    created_at=_now(),
                    updated_at=_now(),
                    confirmed_at=None,
                )
                database.add(row)
                database.flush()
                saved.append(self._public(row))
        return saved

    def add(
        self,
        *,
        kind: str,
        value: str,
        source: str = "user_stated",
        confidence: float = 1.0,
        status: str = "active",
        category: str | None = None,
    ) -> dict:
        if kind not in MEMORY_KINDS:
            raise ValueError("Unknown memory kind")
        if source not in MEMORY_SOURCES:
            raise ValueError("Unknown memory source")
        if status not in MEMORY_STATUSES:
            raise ValueError("Unknown memory status")
        if source == "inferred" and confidence >= 1:
            raise ValueError("Inferred memories must carry confidence below 1")
        cleaned = _clean(value)
        if len(cleaned) < 1:
            raise ValueError("Memory value must not be empty")
        with self.factory() as database, database.begin():
            row = MemoryRecord(
                id=str(uuid4()),
                owner_id=self._owner_id,
                kind=kind,
                key=cleaned.lower(),
                value=cleaned,
                source=source,
                confidence=confidence,
                status=status,
                category=category,
                created_at=_now(),
                updated_at=_now(),
                confirmed_at=None,
            )
            database.add(row)
            database.flush()
            return self._public(row)

    def confirm(self, memory_id: str) -> dict:
        with self.factory() as database, database.begin():
            row = self._row(database, memory_id)
            if row.status == "active" and row.source == "confirmed":
                return self._public(row)
            row.status = "active"
            row.source = "confirmed"
            row.confirmed_at = _now()
            row.updated_at = row.confirmed_at
            return self._public(row)

    def update(
        self, memory_id: str, *, value: str | None = None, status: str | None = None
    ) -> dict:
        if status is not None and status not in MEMORY_STATUSES:
            raise ValueError("Unknown memory status")
        with self.factory() as database, database.begin():
            row = self._row(database, memory_id)
            if value is not None:
                cleaned = _clean(value)
                if not cleaned:
                    raise ValueError("Memory value must not be empty")
                row.value = cleaned
                row.key = cleaned.lower()
                row.source = "confirmed"
                row.confirmed_at = _now()
            if status is not None:
                if status == "pending_confirmation" and row.source == "confirmed":
                    raise Conflict("A confirmed memory cannot return to pending confirmation")
                row.status = status
                if status == "active" and row.source == "inferred":
                    row.source = "confirmed"
                    row.confirmed_at = _now()
            row.updated_at = _now()
            return self._public(row)

    def delete(self, memory_id: str) -> dict:
        with self.factory() as database, database.begin():
            row = self._row(database, memory_id)
            result = self._public(row)
            database.delete(row)
            return result

    def clear(self) -> int:
        with self.factory() as database, database.begin():
            result = database.execute(
                delete(MemoryRecord).where(MemoryRecord.owner_id == self._owner_id)
            )
            return int(result.rowcount or 0)

    def recall(self, query: str, limit: int = 4) -> list[dict]:
        """Return active memories that textually overlap the query."""
        query_tokens = _tokens(query)
        if not query_tokens:
            return []
        scored: list[tuple[int, str, MemoryRecord]] = []
        with self.factory() as database:
            rows = database.scalars(
                select(MemoryRecord).where(
                    MemoryRecord.owner_id == self._owner_id,
                    MemoryRecord.status == "active",
                )
            )
            for row in rows:
                score = len(query_tokens & _tokens(f"{row.key} {row.value} {row.kind}"))
                if score > 0:
                    scored.append((score, row.updated_at, row))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [
            {
                "id": row.id,
                "kind": row.kind,
                "value": row.value,
                "source": row.source,
                "confidence": round(float(row.confidence), 2),
            }
            for _score, _updated, row in scored[:limit]
        ]

    def export(self) -> list[dict]:
        return self.list()

    def purge(self) -> int:
        return self.clear()


__all__ = [
    "INFERRED_CONFIDENCE",
    "MEMORY_KINDS",
    "MEMORY_SOURCES",
    "MEMORY_STATUSES",
    "MemoryStore",
    "extract_candidates",
    "kind_label",
]
