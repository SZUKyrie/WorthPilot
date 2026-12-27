"""Formal accounts, bearer sessions and device management (PRD F9/F10/12.3).

Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes. Bearer tokens are
random, returned to the client once, and stored only as SHA-256 hashes so a
database read never reveals a usable credential. Each token is a device
session that can be listed and revoked independently.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import Boolean, ForeignKey, String, create_engine, delete, event, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

TOKEN_TTL_DAYS = 30
PBKDF2_ITERATIONS = 200_000
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")


class AuthError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class _AuthBase(DeclarativeBase):
    pass


class AccountRecord(_AuthBase):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    email: Mapped[str] = mapped_column(String, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String, default="")
    password_hash: Mapped[str] = mapped_column(String)
    password_salt: Mapped[str] = mapped_column(String)
    personalization_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[str]
    updated_at: Mapped[str]


class AuthTokenRecord(_AuthBase):
    __tablename__ = "auth_tokens"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String, unique=True, index=True)
    device_name: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[str]
    last_used_at: Mapped[str | None] = mapped_column(nullable=True)
    expires_at: Mapped[str]
    revoked_at: Mapped[str | None] = mapped_column(nullable=True)


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def normalize_email(email: str) -> str:
    cleaned = email.strip().lower()
    if len(cleaned) > 254 or not _EMAIL.match(cleaned):
        raise AuthError("invalid_email", "Enter a valid email address")
    return cleaned


def validate_password(password: str) -> str:
    if not isinstance(password, str) or not (
        MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH
    ):
        raise AuthError(
            "invalid_password",
            f"Password must be {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters",
        )
    return password


def _hash_password(password: str, salt: bytes) -> str:
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return digest.hex()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _public_account(row: AccountRecord) -> dict:
    return {
        "id": row.id,
        "email": row.email,
        "display_name": row.display_name,
        "personalization_enabled": bool(row.personalization_enabled),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _public_token(row: AuthTokenRecord) -> dict:
    return {
        "id": row.id,
        "device_name": row.device_name,
        "created_at": row.created_at,
        "last_used_at": row.last_used_at,
        "expires_at": row.expires_at,
        "revoked_at": row.revoked_at,
    }


class AccountStore:
    def __init__(self, database_url: str):
        self.engine = create_engine(
            database_url, connect_args={"check_same_thread": False, "timeout": 10}
        )

        @event.listens_for(self.engine, "connect")
        def configure_sqlite(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=10000")

        self.factory = sessionmaker(self.engine, expire_on_commit=False)

    def create_schema(self) -> None:
        try:
            _AuthBase.metadata.create_all(self.engine)
        except SQLAlchemyError:
            raise AuthError("storage_unavailable", "Could not initialize account storage") from None

    def close(self) -> None:
        self.engine.dispose()

    def _issue_token(self, database, account_id: str, device_name: str) -> dict:
        raw = secrets.token_urlsafe(32)
        record = AuthTokenRecord(
            id=str(uuid4()),
            account_id=account_id,
            token_hash=_token_hash(raw),
            device_name=(device_name or "").strip()[:80],
            created_at=_iso(_now()),
            last_used_at=None,
            expires_at=_iso(_now() + timedelta(days=TOKEN_TTL_DAYS)),
            revoked_at=None,
        )
        database.add(record)
        database.flush()
        return {"token": raw, "token_type": "bearer", "session": _public_token(record)}

    def register(
        self, email: str, password: str, *, display_name: str = "", device_name: str = ""
    ) -> dict:
        cleaned_email = normalize_email(email)
        validate_password(password)
        salt = secrets.token_bytes(16)
        account = AccountRecord(
            id=str(uuid4()),
            email=cleaned_email,
            display_name=(display_name or "").strip()[:80],
            password_hash=_hash_password(password, salt),
            password_salt=salt.hex(),
            personalization_enabled=True,
            created_at=_iso(_now()),
            updated_at=_iso(_now()),
        )
        try:
            with self.factory() as database, database.begin():
                database.add(account)
                database.flush()
                issued = self._issue_token(database, account.id, device_name)
                return {"account": _public_account(account), **issued}
        except IntegrityError:
            raise AuthError("email_taken", "An account with this email already exists") from None

    def login(self, email: str, password: str, *, device_name: str = "") -> dict:
        try:
            cleaned_email = normalize_email(email)
        except AuthError:
            raise AuthError("invalid_credentials", "Email or password is incorrect") from None
        with self.factory() as database:
            account = database.scalar(
                select(AccountRecord).where(AccountRecord.email == cleaned_email)
            )
            if account is None or not isinstance(password, str):
                raise AuthError("invalid_credentials", "Email or password is incorrect")
            candidate = _hash_password(password, bytes.fromhex(account.password_salt))
            if not hmac.compare_digest(candidate, account.password_hash):
                raise AuthError("invalid_credentials", "Email or password is incorrect")
            issued = self._issue_token(database, account.id, device_name)
            database.commit()
            return {"account": _public_account(account), **issued}

    def authenticate(self, raw_token: str) -> dict | None:
        if not raw_token or len(raw_token) > 256:
            return None
        token_hash = _token_hash(raw_token)
        now = _now()
        with self.factory() as database:
            record = database.scalar(
                select(AuthTokenRecord).where(AuthTokenRecord.token_hash == token_hash)
            )
            if record is None or record.revoked_at is not None:
                return None
            if datetime.fromisoformat(record.expires_at) <= now:
                return None
            account = database.get(AccountRecord, record.account_id)
            if account is None:
                return None
            record.last_used_at = _iso(now)
            database.commit()
            return _public_account(account)

    def account(self, account_id: str) -> dict:
        with self.factory() as database:
            account = database.get(AccountRecord, account_id)
            if account is None:
                raise AuthError("account_not_found", "Account not found")
            return _public_account(account)

    def set_personalization(self, account_id: str, enabled: bool) -> dict:
        with self.factory() as database, database.begin():
            account = database.get(AccountRecord, account_id)
            if account is None:
                raise AuthError("account_not_found", "Account not found")
            account.personalization_enabled = bool(enabled)
            account.updated_at = _iso(_now())
            return _public_account(account)

    def update_profile(self, account_id: str, display_name: str) -> dict:
        with self.factory() as database, database.begin():
            account = database.get(AccountRecord, account_id)
            if account is None:
                raise AuthError("account_not_found", "Account not found")
            account.display_name = (display_name or "").strip()[:80]
            account.updated_at = _iso(_now())
            return _public_account(account)

    def tokens(self, account_id: str) -> list[dict]:
        with self.factory() as database:
            rows = database.scalars(
                select(AuthTokenRecord)
                .where(AuthTokenRecord.account_id == account_id)
                .order_by(AuthTokenRecord.created_at.desc())
            )
            return [_public_token(row) for row in rows]

    def revoke_token(self, account_id: str, token_id: str) -> dict:
        with self.factory() as database, database.begin():
            record = database.get(AuthTokenRecord, token_id)
            if record is None or record.account_id != account_id:
                raise AuthError("token_not_found", "Device session not found")
            if record.revoked_at is None:
                record.revoked_at = _iso(_now())
            return _public_token(record)

    def logout(self, raw_token: str) -> bool:
        if not raw_token:
            return False
        token_hash = _token_hash(raw_token)
        with self.factory() as database, database.begin():
            record = database.scalar(
                select(AuthTokenRecord).where(AuthTokenRecord.token_hash == token_hash)
            )
            if record is None or record.revoked_at is not None:
                return False
            record.revoked_at = _iso(_now())
            return True

    def delete_account(self, account_id: str) -> None:
        with self.factory() as database, database.begin():
            database.execute(
                delete(AuthTokenRecord).where(AuthTokenRecord.account_id == account_id)
            )
            database.execute(delete(AccountRecord).where(AccountRecord.id == account_id))


__all__ = [
    "MAX_PASSWORD_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "TOKEN_TTL_DAYS",
    "AccountStore",
    "AuthError",
    "normalize_email",
    "validate_password",
]
