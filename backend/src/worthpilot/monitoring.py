"""Log redaction, in-process metrics, alert rules and a small circuit breaker.

PRD 12.3: secrets, cookies, passwords and auth headers must never reach logs.
PRD 13.2: production needs monitoring and alerting.
PRD 12.2: a failing dependency must not crash the service; callers can consult a
circuit breaker before retrying an external call.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any

REDACTED = "[redacted]"

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "password_hash",
        "password_salt",
        "token",
        "token_hash",
        "access_token",
        "refresh_token",
        "claim_token",
        "api_key",
        "apikey",
        "secret",
        "client_secret",
        "cookie",
        "cookies",
        "authorization",
        "set-cookie",
        "x-api-key",
        "session_token",
    }
)

_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{4,}")
_KEY_VALUE = re.compile(
    r"(?i)\b((?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|passwd|"
    r"secret|client[_-]?secret|cookie|authorization|set-cookie|x-api-key)"
    r"\s*[:=]\s*)(?!bearer\b)\"?([^\s,;\"'}]+)\"?"
)
_QUOTED = re.compile(
    r"(?i)(\"(?:api[_-]?key|access_token|refresh_token|token|password|secret|"
    r"client_secret|cookie|authorization)\"\s*:\s*\")[^\"]*(\")"
)
_KNOWN_PREFIX = re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}\b")
_JD_COOKIE = re.compile(r"\b(pt_key|pt_pin|thor|pin)=([^;\s]+)", re.IGNORECASE)


def redact(text: str) -> str:
    """Mask credentials, tokens and cookies in a string."""
    if not text:
        return text
    cleaned = _JD_COOKIE.sub(lambda match: f"{match.group(1)}={REDACTED}", text)
    cleaned = _BEARER.sub(lambda match: f"{match.group(1)} {REDACTED}", cleaned)
    cleaned = _QUOTED.sub(lambda match: f"{match.group(1)}{REDACTED}{match.group(2)}", cleaned)
    cleaned = _KEY_VALUE.sub(lambda match: f"{match.group(1)}{REDACTED}", cleaned)
    cleaned = _KNOWN_PREFIX.sub(REDACTED, cleaned)
    return cleaned


def sanitize_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a structured log payload with sensitive values masked."""
    sanitized: dict[str, Any] = {}
    for key, value in fields.items():
        lowered = str(key).lower()
        if lowered in SENSITIVE_KEYS or any(
            marker in lowered for marker in ("password", "secret", "cookie", "authorization")
        ):
            sanitized[key] = REDACTED
        elif isinstance(value, dict):
            sanitized[key] = sanitize_fields(value)
        elif isinstance(value, (list, tuple)):
            sanitized[key] = [sanitize_fields(v) if isinstance(v, dict) else v for v in value]
        elif isinstance(value, str):
            sanitized[key] = redact(value)
        else:
            sanitized[key] = value
    return sanitized


class RedactingFilter(logging.Filter):
    """Logging filter that removes credentials from the rendered message."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = redact(rendered)
        record.args = ()
        return True


def install_redaction(logger: logging.Logger | None = None) -> RedactingFilter:
    target = logger or logging.getLogger()
    for existing in target.filters:
        if isinstance(existing, RedactingFilter):
            return existing
    handler_filter = RedactingFilter()
    target.addFilter(handler_filter)
    for handler in target.handlers:
        if not any(isinstance(item, RedactingFilter) for item in handler.filters):
            handler.addFilter(handler_filter)
    return handler_filter


def log_event(logger: logging.Logger, event: str, **fields: Any) -> None:
    logger.info("%s %s", event, json.dumps(sanitize_fields(fields), ensure_ascii=False))


ALERT_RULES: dict[str, float] = {
    "runs_failed": 5,
    "model_failures": 3,
    "source_failures": 5,
    "auth_failures": 20,
    "server_errors": 5,
}


class MetricsRegistry:
    """Thread-safe counters and timing summaries with threshold alerts."""

    def __init__(self, alert_rules: dict[str, float] | None = None):
        self._lock = threading.Lock()
        self._counters: dict[str, float] = {}
        self._timings: dict[str, dict[str, float]] = {}
        self._alert_rules = dict(ALERT_RULES if alert_rules is None else alert_rules)

    def inc(self, name: str, amount: float = 1) -> None:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + amount

    def observe(self, name: str, seconds: float) -> None:
        with self._lock:
            entry = self._timings.setdefault(
                name, {"count": 0, "total_seconds": 0.0, "max_seconds": 0.0}
            )
            entry["count"] += 1
            entry["total_seconds"] += max(0.0, seconds)
            entry["max_seconds"] = max(entry["max_seconds"], max(0.0, seconds))

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._timings.clear()

    def alerts(self) -> list[dict]:
        with self._lock:
            counters = dict(self._counters)
        alerts = []
        for name, threshold in self._alert_rules.items():
            value = counters.get(name, 0)
            if value > threshold:
                alerts.append({"name": name, "value": value, "threshold": threshold})
        return alerts

    def snapshot(self) -> dict:
        with self._lock:
            counters = dict(self._counters)
            timings = {}
            for name, entry in self._timings.items():
                count = entry["count"]
                timings[name] = {
                    "count": count,
                    "total_seconds": round(entry["total_seconds"], 6),
                    "average_seconds": round(entry["total_seconds"] / count, 6) if count else 0.0,
                    "max_seconds": round(entry["max_seconds"], 6),
                }
        return {"counters": counters, "timings": timings, "alerts": self.alerts()}


METRICS = MetricsRegistry()


class CircuitBreaker:
    """Stop calling a failing dependency for a cool-down window."""

    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 3,
        reset_seconds: float = 30.0,
        clock=time.monotonic,
    ):
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_seconds = reset_seconds
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None

    def allow(self) -> bool:
        if self._opened_at is None:
            return True
        if self._clock() - self._opened_at >= self.reset_seconds:
            self._opened_at = None
            self._failures = 0
            return True
        return False

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.failure_threshold:
            self._opened_at = self._clock()

    def snapshot(self) -> dict:
        return {
            "name": self.name,
            "state": "open" if self._opened_at is not None and not self.allow() else "closed",
            "failures": self._failures,
        }


__all__ = [
    "ALERT_RULES",
    "METRICS",
    "REDACTED",
    "SENSITIVE_KEYS",
    "CircuitBreaker",
    "MetricsRegistry",
    "RedactingFilter",
    "install_redaction",
    "log_event",
    "redact",
    "sanitize_fields",
]
