import json
import logging
import time

from worthpilot.monitoring import (
    ALERT_RULES,
    REDACTED,
    CircuitBreaker,
    MetricsRegistry,
    RedactingFilter,
    install_redaction,
    log_event,
    redact,
    sanitize_fields,
)


def test_redact_masks_bearer_tokens_key_values_and_cookies():
    assert redact("Authorization: Bearer abcdef123456") == f"Authorization: Bearer {REDACTED}"
    assert "secret-value" not in redact("password=secret-value")
    assert "s3cr3t" not in redact('{"token": "s3cr3t"}')
    assert redact("api_key: sk-1234567890abcdef") == f"api_key: {REDACTED}"
    jd = redact("Cookie: pt_key=AAAA; pt_pin=BBBB; thor=CCCC")
    assert "AAAA" not in jd and "BBBB" not in jd and "CCCC" not in jd
    assert redact("") == ""
    assert redact("plain message") == "plain message"


def test_sanitize_fields_recurses_and_masks_sensitive_keys():
    payload = {
        "password": "hunter2",
        "token": "tok",
        "nested": {"authorization": "Bearer xyz", "note": "api_key=abc123"},
        "items": [{"cookie": "sid=1"}, "plain"],
        "count": 3,
    }
    cleaned = sanitize_fields(payload)
    assert cleaned["password"] == REDACTED
    assert cleaned["token"] == REDACTED
    assert cleaned["nested"]["authorization"] == REDACTED
    assert "abc123" not in cleaned["nested"]["note"]
    assert cleaned["items"][0]["cookie"] == REDACTED
    assert cleaned["items"][1] == "plain"
    assert cleaned["count"] == 3
    assert payload["password"] == "hunter2"


def test_redacting_filter_and_install_redaction_scrub_log_records():
    logger = logging.getLogger("worthpilot.test.redaction")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    stream = []

    class Capture(logging.Handler):
        def emit(self, record):
            stream.append(self.format(record))

    handler = Capture()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    try:
        installed = install_redaction(logger)
        assert isinstance(installed, RedactingFilter)
        assert install_redaction(logger) is installed
        logger.info("calling with Bearer abcdefgh12345 password=hunter2")
        assert "abcdefgh12345" not in stream[-1]
        assert "hunter2" not in stream[-1]
        assert REDACTED in stream[-1]
        log_event(logger, "login", email="a@b.co", password="hunter2", nested={"cookie": "c=1"})
        line = stream[-1]
        assert "hunter2" not in line and "c=1" not in line
        event_name, payload = line.split(" ", 1)
        assert event_name == "login"
        assert json.loads(payload)["password"] == REDACTED
    finally:
        logger.removeHandler(handler)


def test_metrics_registry_counts_observes_and_raises_alerts():
    registry = MetricsRegistry(alert_rules={"runs_failed": 2, "server_errors": 1})
    registry.inc("runs_failed")
    registry.inc("runs_failed")
    assert registry.alerts() == []
    registry.inc("runs_failed")
    registry.observe("request_seconds", 0.5)
    registry.observe("request_seconds", 1.5)
    snapshot = registry.snapshot()
    assert snapshot["counters"]["runs_failed"] == 3
    timing = snapshot["timings"]["request_seconds"]
    assert timing["count"] == 2
    assert timing["total_seconds"] == 2.0
    assert timing["average_seconds"] == 1.0
    assert timing["max_seconds"] == 1.5
    assert snapshot["alerts"] == [{"name": "runs_failed", "value": 3, "threshold": 2}]
    registry.reset()
    assert registry.snapshot() == {"counters": {}, "timings": {}, "alerts": []}


def test_metrics_registry_default_alert_rules():
    registry = MetricsRegistry()
    for name, threshold in ALERT_RULES.items():
        registry.inc(name, threshold)
    assert registry.alerts() == []
    registry.inc("auth_failures", 1)
    assert [alert["name"] for alert in registry.alerts()] == ["auth_failures"]


def test_circuit_breaker_opens_and_recovers_after_cooldown():
    clock = {"now": 0.0}
    breaker = CircuitBreaker(
        "catalog", failure_threshold=2, reset_seconds=10, clock=lambda: clock["now"]
    )
    assert breaker.allow() is True
    breaker.record_failure()
    assert breaker.allow() is True
    assert breaker.snapshot()["state"] == "closed"
    breaker.record_failure()
    assert breaker.allow() is False
    assert breaker.snapshot() == {"name": "catalog", "state": "open", "failures": 2}
    clock["now"] = 9.9
    assert breaker.allow() is False
    clock["now"] = 10.0
    assert breaker.allow() is True
    assert breaker.snapshot()["state"] == "closed"
    assert breaker.snapshot()["failures"] == 0


def test_circuit_breaker_success_resets_failure_count():
    breaker = CircuitBreaker("mcp", failure_threshold=3, reset_seconds=60)
    breaker.record_failure()
    breaker.record_failure()
    breaker.record_success()
    breaker.record_failure()
    assert breaker.allow() is True
    assert breaker.snapshot()["failures"] == 1
    assert time.monotonic() > 0
