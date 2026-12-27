from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator
from sqlalchemy import JSON, BigInteger, CheckConstraint, String, create_engine, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool

PreferenceName = Literal["lower_price", "more_ram", "more_storage"]
Category = Annotated[str, Field(strict=True, pattern=r"^[a-z][a-z0-9_]{0,31}$", max_length=32)]
MAX_EXPECTED_REVISION = 9_007_199_254_740_990
ExpectedRevision = Annotated[int, Field(strict=True, ge=0, le=MAX_EXPECTED_REVISION)]
DEFAULT_PREFERENCE_DATABASE_URL = (
    f"sqlite:///{Path(__file__).resolve().parents[3] / '.data' / 'preferences.sqlite3'}"
)
_category_adapter = TypeAdapter(Category)
_revision_adapter = TypeAdapter(ExpectedRevision)


class PreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: ExpectedRevision
    confirmed: bool = Field(strict=True)
    preferences: list[PreferenceName] = Field(strict=True, max_length=3)

    @field_validator("confirmed")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Explicit confirmation is required")
        return value

    @field_validator("preferences")
    @classmethod
    def require_distinct_preferences(cls, value: list[PreferenceName]) -> list[PreferenceName]:
        if len(set(value)) != len(value):
            raise ValueError("Preferences must be distinct")
        return value


class PreferenceSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Category
    revision: int = Field(ge=0)
    preferences: list[PreferenceName]
    updated_at: datetime | None


class PreferenceConflict(Exception):
    pass


class PreferenceStorageError(Exception):
    pass


class _PreferenceBase(DeclarativeBase):
    pass


class _PreferenceRecord(_PreferenceBase):
    __tablename__ = "preferences"
    __table_args__ = (
        CheckConstraint("revision > 0", name="preference_positive_revision"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    owner_id: Mapped[str] = mapped_column(
        String(128).with_variant(String(128, collation="utf8mb4_bin"), "mysql"), primary_key=True
    )
    category: Mapped[str] = mapped_column(
        String(32).with_variant(String(32, collation="utf8mb4_bin"), "mysql"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    preferences: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False)


class PreferenceStore:
    def __init__(
        self, database_url: str = DEFAULT_PREFERENCE_DATABASE_URL, owner_id: str = "local-user"
    ):
        if (
            not isinstance(owner_id, str)
            or not 1 <= len(owner_id) <= 128
            or owner_id != owner_id.strip()
            or any(ord(character) < 32 for character in owner_id)
        ):
            raise ValueError("Invalid preference owner")
        try:
            url = make_url(database_url)
        except (SQLAlchemyError, TypeError, ValueError):
            raise ValueError("Invalid preference database URL") from None
        if url.drivername not in {"sqlite", "sqlite+pysqlite", "mysql+pymysql"}:
            raise ValueError("Preferences require SQLite or an explicit mysql+pymysql URL")
        self._owner_id = owner_id
        self._sqlite_path = None
        options = {"hide_parameters": True, "echo": False}
        if url.get_backend_name() == "sqlite":
            options["connect_args"] = {"check_same_thread": False, "timeout": 10}
            if url.database and url.database != ":memory:":
                if url.query:
                    raise ValueError("SQLite preference URLs must use a plain local file path")
                self._sqlite_path = Path(url.database)
            else:
                options["poolclass"] = StaticPool
        else:
            if not url.database:
                raise ValueError("MySQL preferences require an explicit database name")
            options["connect_args"] = {
                "connect_timeout": 5,
                "read_timeout": 5,
                "write_timeout": 5,
                "local_infile": False,
            }
        try:
            self.engine = create_engine(url, **options)
        except ImportError:
            raise PreferenceStorageError("Install the optional worthpilot[mysql] extra") from None
        except (SQLAlchemyError, TypeError, ValueError):
            raise PreferenceStorageError("Could not configure preference storage") from None

    @property
    def owner_id(self) -> str:
        return self._owner_id

    def create_schema(self) -> None:
        try:
            if self._sqlite_path is not None:
                self._sqlite_path.parent.mkdir(parents=True, exist_ok=True)
            _PreferenceBase.metadata.create_all(self.engine)
        except (SQLAlchemyError, OSError):
            raise PreferenceStorageError("Could not initialize preference storage") from None

    def close(self) -> None:
        self.engine.dispose()

    def get(self, category: str = "laptop") -> PreferenceSnapshot:
        category = _category_adapter.validate_python(category)
        table = _PreferenceRecord.__table__
        try:
            with self.engine.connect() as connection:
                record = (
                    connection.execute(
                        select(
                            table.c.category,
                            table.c.revision,
                            table.c.preferences,
                            table.c.updated_at,
                        ).where(table.c.owner_id == self._owner_id, table.c.category == category)
                    )
                    .mappings()
                    .one_or_none()
                )
        except SQLAlchemyError:
            raise PreferenceStorageError("Could not read preference storage") from None
        if record is None:
            return PreferenceSnapshot(
                category=category, revision=0, preferences=[], updated_at=None
            )
        return PreferenceSnapshot.model_validate(dict(record))

    def save(
        self,
        preferences: list[PreferenceName],
        *,
        expected_revision: int,
        confirmed: bool,
        category: str = "laptop",
    ) -> PreferenceSnapshot:
        payload = PreferenceUpdate(
            expected_revision=expected_revision, confirmed=confirmed, preferences=preferences
        )
        return self._replace(
            _category_adapter.validate_python(category),
            payload.expected_revision,
            payload.preferences,
        )

    def delete(self, *, expected_revision: int, category: str = "laptop") -> PreferenceSnapshot:
        return self._replace(
            _category_adapter.validate_python(category),
            _revision_adapter.validate_python(expected_revision),
            [],
        )

    def purge(self) -> int:
        """Remove every stored preference row for this owner (account deletion)."""
        table = _PreferenceRecord.__table__
        try:
            with self.engine.begin() as connection:
                result = connection.execute(
                    table.delete().where(table.c.owner_id == self._owner_id)
                )
                return int(result.rowcount or 0)
        except SQLAlchemyError:
            raise PreferenceStorageError("Could not delete preference storage") from None

    def _replace(
        self, category: str, expected_revision: int, preferences: list[PreferenceName]
    ) -> PreferenceSnapshot:
        snapshot = PreferenceSnapshot(
            category=category,
            revision=expected_revision + 1,
            preferences=preferences,
            updated_at=datetime.now(UTC),
        )
        table = _PreferenceRecord.__table__
        values = {
            "revision": snapshot.revision,
            "preferences": snapshot.preferences,
            "updated_at": snapshot.updated_at.isoformat(),
        }
        try:
            with self.engine.begin() as connection:
                if expected_revision == 0:
                    connection.execute(
                        table.insert().values(owner_id=self._owner_id, category=category, **values)
                    )
                else:
                    result = connection.execute(
                        update(table)
                        .where(
                            table.c.owner_id == self._owner_id,
                            table.c.category == category,
                            table.c.revision == expected_revision,
                        )
                        .values(**values)
                    )
                    if result.rowcount != 1:
                        raise PreferenceConflict("Preference revision conflict")
        except IntegrityError:
            raise PreferenceConflict("Preference revision conflict") from None
        except SQLAlchemyError:
            raise PreferenceStorageError("Could not write preference storage") from None
        return snapshot
