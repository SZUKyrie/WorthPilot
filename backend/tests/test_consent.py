import pytest
from fastapi.testclient import TestClient

from worthpilot.consent import (
    CONSENT_TYPES,
    EXPLANATION_VERSION,
    explanation_for,
    parse_consent_reply,
    require_granted,
)
from worthpilot.persistence import Conflict, NotFound, Repository


def test_every_consent_type_has_versioned_explanation():
    for consent_type in CONSENT_TYPES:
        explanation, version = explanation_for(consent_type)
        assert version == EXPLANATION_VERSION
        assert "Why:" in explanation
        assert "What happens:" in explanation
        assert "Sign-in:" in explanation
    with pytest.raises(ValueError, match="Unknown consent type"):
        explanation_for("not-a-consent")


@pytest.mark.parametrize(
    ("message", "decision"),
    [
        ("可以", "allow"),
        ("好的，查吧", "allow"),
        ("同意", "allow"),
        ("yes", "allow"),
        ("OK", "allow"),
        ("go ahead", "allow"),
        ("不可以", "deny"),
        ("不同意", "deny"),
        ("不要查了", "deny"),
        ("不用", "deny"),
        ("no", "deny"),
        ("do not", "deny"),
        ("not now", "deny"),
        ("你好", "ambiguous"),
        ("随便", "ambiguous"),
        ("", "ambiguous"),
        ("???", "ambiguous"),
        ("也许吧", "ambiguous"),
    ],
)
def test_parse_consent_reply(message, decision):
    assert parse_consent_reply(message) == decision


def test_request_consent_records_type_scope_version_and_time(repository):
    session = repository.create_session()
    consent = repository.request_consent(session["id"], "xhs_research", {"terms": ["laptop"]})
    assert consent["type"] == "xhs_research"
    assert consent["scope"] == {"terms": ["laptop"]}
    assert consent["explanation_version"] == EXPLANATION_VERSION
    assert consent["status"] == "pending"
    assert consent["created_at"]
    assert "owner_id" not in consent
    assert repository.pending_consent(session["id"])["id"] == consent["id"]


def test_ambiguous_reply_never_grants_and_keeps_consent_pending(repository):
    session = repository.create_session()
    consent = repository.request_consent(session["id"], "continue_product_search")
    decision, record = _reply(repository, session["id"], "随便")
    assert decision == "ambiguous"
    assert record["id"] == consent["id"]
    assert record["status"] == "pending"
    assert repository.consent(consent["id"])["status"] == "pending"
    assert repository.consent(consent["id"])["decided_at"] is None


def test_deny_reply_records_choice_and_blocks_action(repository):
    session = repository.create_session()
    consent = repository.request_consent(session["id"], "price_watch")
    decision, record = _reply(repository, session["id"], "不要")
    assert decision == "deny"
    assert record["status"] == "denied"
    assert record["choice"] == "deny"
    assert record["decision_source"] == "reply"
    assert record["decided_at"]
    with pytest.raises(ValueError, match="not granted"):
        require_granted(repository, consent["id"], "price_watch")


def test_reply_only_applies_to_the_current_pending_consent(repository):
    session = repository.create_session()
    first = repository.request_consent(session["id"], "xhs_research")
    repository.decide_consent(first["id"], False)
    decision, record = _reply(repository, session["id"], "可以")
    assert decision == "ambiguous"
    assert record is None
    second = repository.request_consent(session["id"], "price_watch")
    decision, record = _reply(repository, session["id"], "可以")
    assert decision == "allow"
    assert record["id"] == second["id"]
    assert record["status"] == "granted"


def test_consent_can_be_revoked_before_execution_only(repository):
    session = repository.create_session()
    consent = repository.request_consent(session["id"], "xhs_research")
    with pytest.raises(Conflict):
        repository.revoke_consent(consent["id"])
    granted = repository.decide_consent(consent["id"], True)
    assert granted["status"] == "granted"
    revoked = repository.revoke_consent(consent["id"])
    assert revoked["status"] == "revoked"
    assert revoked["revoked_at"]
    with pytest.raises(ValueError, match="not granted"):
        require_granted(repository, consent["id"], "xhs_research")

    other = repository.request_consent(session["id"], "price_watch")
    repository.decide_consent(other["id"], True)
    repository.mark_consent_executed(other["id"])
    with pytest.raises(Conflict, match="already used"):
        repository.revoke_consent(other["id"])


def test_decided_consent_cannot_be_decided_again(repository):
    session = repository.create_session()
    consent = repository.request_consent(session["id"], "xhs_research")
    repository.decide_consent(consent["id"], True)
    with pytest.raises(Conflict, match="no longer pending"):
        repository.decide_consent(consent["id"], False)


def test_require_granted_checks_type(repository):
    session = repository.create_session()
    consent = repository.request_consent(session["id"], "xhs_research")
    repository.decide_consent(consent["id"], True)
    assert require_granted(repository, consent["id"], "xhs_research")["status"] == "granted"
    with pytest.raises(ValueError, match="does not match"):
        require_granted(repository, consent["id"], "price_watch")


def test_consents_are_isolated_per_owner(settings):
    from worthpilot.persistence import migrate

    migrate(settings.database_url)
    owner = Repository(settings.database_url, owner_id="owner-a")
    other = Repository(settings.database_url, owner_id="owner-b")
    try:
        session = owner.create_session()
        consent = owner.request_consent(session["id"], "xhs_research")
        assert [row["id"] for row in owner.consents()] == [consent["id"]]
        assert other.consents() == []
        with pytest.raises(NotFound):
            other.consent(consent["id"])
        with pytest.raises(NotFound):
            other.decide_consent(consent["id"], True)
        with pytest.raises(NotFound):
            other.request_consent(session["id"], "price_watch")
    finally:
        owner.engine.dispose()
        other.engine.dispose()


def test_consent_api_flow(app):
    with TestClient(app) as client:
        session = client.post("/api/v1/sessions").json()
        created = client.post(
            f"/api/v1/sessions/{session['id']}/consents",
            json={"type": "xhs_research", "scope": {"terms": ["laptop"]}},
        )
        assert created.status_code == 201
        consent_id = created.json()["id"]
        assert created.json()["status"] == "pending"

        reply = client.post(
            f"/api/v1/sessions/{session['id']}/consent-reply",
            json={"message": "也许吧"},
        )
        assert reply.status_code == 200
        assert reply.json()["decision"] == "ambiguous"
        assert reply.json()["consent"]["status"] == "pending"

        decided = client.post(f"/api/v1/consents/{consent_id}/decision", json={"allowed": True})
        assert decided.status_code == 200
        assert decided.json()["status"] == "granted"

        revoked = client.post(f"/api/v1/consents/{consent_id}/revoke")
        assert revoked.status_code == 200
        assert revoked.json()["status"] == "revoked"

        assert client.post(f"/api/v1/consents/{consent_id}/revoke").status_code == 409
        listed = client.get(f"/api/v1/sessions/{session['id']}/consents")
        assert listed.status_code == 200
        assert [row["id"] for row in listed.json()] == [consent_id]

        rejected = client.post(
            f"/api/v1/sessions/{session['id']}/consents", json={"type": "unknown"}
        )
        assert rejected.status_code == 422
        assert client.get("/api/v1/consents/does-not-exist").status_code == 404


def _reply(repository, session_id, message):
    from worthpilot.consent import decide_from_reply

    return decide_from_reply(repository, session_id, message)
