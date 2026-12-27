"""Consent-gated Xiaohongshu public-note research (PRD F3) — offline tests."""

from fastapi.testclient import TestClient

from worthpilot.adapters import SourceError
from worthpilot.chat import handle_message
from worthpilot.domain import utcnow
from worthpilot.research import (
    research_reply,
    research_terms_from_message,
    run_research,
)
from worthpilot.xiaohongshu import PublicNoteEvidence, XiaohongshuAdapter

NOTE_ID = "a" * 24
NOTE = PublicNoteEvidence(
    evidence_id="xhs-note-" + NOTE_ID,
    note_id=NOTE_ID,
    matched_terms=("笔记本",),
    title="离线构造：轻薄本使用一个月",
    excerpt="离线构造：作者主观说续航一般，偶尔发热，不是规格。",
    source_url="https://www.xiaohongshu.com/explore/" + NOTE_ID,
    observed_at=utcnow(),
    mentioned_topics=("续航", "发热"),
)


def xhs_settings(settings, **changes):
    return settings.model_copy(
        update={
            "data_mode": "live",
            "live_source": "shop",
            "allow_shop_calls": True,
            "allow_xhs_calls": True,
            "xhs_access_approved": True,
            "xhs_storage_approved": True,
            "xhs_mcp_url": "http://127.0.0.1:18060/mcp",
        }
        | changes
    )


def fake_research(calls, notes=None, error=None):
    async def research(adapter, query, approved_terms):
        calls.append((query, list(approved_terms)))
        if error is not None:
            raise error
        return list(notes or [])

    return research


def test_research_terms_prefer_specific_terms_and_stay_bounded():
    terms = research_terms_from_message("想买一台笔记本电脑，用来办公和写代码，看重续航和散热")
    assert terms == ["笔记本电脑", "写代码", "办公", "续航", "散热"]
    assert "电脑" not in terms and "笔记本" not in terms
    assert research_terms_from_message("gaming laptop battery life reviews") == [
        "laptop",
        "gaming",
    ]
    assert research_terms_from_message("帮我看看小红书上的测评") == []


def test_run_research_uses_only_bounded_terms_and_real_links(settings, monkeypatch):
    calls = []
    monkeypatch.setattr(XiaohongshuAdapter, "research", fake_research(calls, [NOTE]))
    outcome = run_research(xhs_settings(settings), {"terms": ["笔记本", "not-in-vocabulary"]})
    assert outcome["status"] == "collected"
    assert outcome["terms"] == ["笔记本"]
    assert calls == [("笔记本", ["笔记本"])]
    assert outcome["notes"][0]["source_url"] == NOTE.source_url
    assert outcome["notes"][0]["usable_for_constraints"] is False
    assert outcome["notes"][0]["product_identity_verified"] is False
    reply = research_reply(outcome)
    assert NOTE.title in reply and NOTE.source_url in reply
    assert "query product prices" in reply


def test_run_research_never_calls_when_terms_are_empty(settings, monkeypatch):
    calls = []
    monkeypatch.setattr(XiaohongshuAdapter, "research", fake_research(calls))
    outcome = run_research(xhs_settings(settings), {"terms": ["随便搜搜"]})
    assert outcome["status"] == "needs_terms"
    assert not calls
    assert "category or use case" in research_reply(outcome)


def test_run_research_blocks_in_demo_mode_and_when_unconfigured(settings, monkeypatch):
    calls = []
    monkeypatch.setattr(XiaohongshuAdapter, "research", fake_research(calls))
    demo = run_research(settings, {"terms": ["笔记本"]})
    assert demo["status"] == "blocked" and demo["reason"] == "demo"
    assert not demo["notes"] and not calls
    assert "Demo mode" in research_reply(demo) and "No notes are shown" in research_reply(demo)

    blocked = run_research(xhs_settings(settings, allow_xhs_calls=False), {"terms": ["笔记本"]})
    assert blocked["status"] == "blocked"
    assert not blocked["notes"] and not calls


def test_run_research_login_required_is_reported_not_bypassed(settings, monkeypatch):
    calls = []
    monkeypatch.setattr(
        XiaohongshuAdapter,
        "research",
        fake_research(calls, error=SourceError("login_required", "not logged in")),
    )
    outcome = run_research(xhs_settings(settings), {"terms": ["笔记本"]})
    assert outcome["status"] == "blocked" and outcome["reason"] == "login_required"
    assert outcome["notes"] == []
    reply = research_reply(outcome)
    assert "sign in" in reply.lower() and "QR" in reply and "No notes are shown" in reply


def test_chat_research_allow_runs_read_only_search_and_asks_about_prices(
    repository, settings, monkeypatch
):
    calls = []
    monkeypatch.setattr(XiaohongshuAdapter, "research", fake_research(calls, [NOTE]))
    session = repository.create_session()
    session_id = session["id"]
    asked = handle_message(repository, settings, session_id, "帮我看看小红书上的笔记本测评")
    assert asked["kind"] == "consent_requested"
    assert asked["consent"]["type"] == "xhs_research"
    assert asked["consent"]["scope"]["terms"] == ["笔记本"]
    assert not calls

    allowed = handle_message(repository, xhs_settings(settings), session_id, "可以")
    assert allowed["kind"] == "consent" and allowed["decision"] == "allow"
    assert calls == [("笔记本", ["笔记本"])]
    assert allowed["research"]["status"] == "collected"
    assert NOTE.source_url in allowed["reply"]
    assert "query product prices" in allowed["reply"]
    done = repository.consent(asked["consent"]["id"])
    assert done["status"] == "granted" and done["executed_at"] is not None


def test_chat_research_deny_never_calls_the_mcp_service(repository, settings, monkeypatch):
    calls = []
    monkeypatch.setattr(XiaohongshuAdapter, "research", fake_research(calls, [NOTE]))
    session = repository.create_session()
    session_id = session["id"]
    asked = handle_message(repository, settings, session_id, "帮我看看小红书上的笔记本测评")
    denied = handle_message(repository, xhs_settings(settings), session_id, "不可以")
    assert denied["kind"] == "consent" and denied["decision"] == "deny"
    assert "research" not in denied
    assert not calls
    assert repository.consent(asked["consent"]["id"])["executed_at"] is None


def test_chat_research_allow_without_terms_asks_for_a_category(repository, settings, monkeypatch):
    calls = []
    monkeypatch.setattr(XiaohongshuAdapter, "research", fake_research(calls, [NOTE]))
    session = repository.create_session()
    session_id = session["id"]
    asked = handle_message(repository, settings, session_id, "帮我看看小红书上的测评")
    allowed = handle_message(repository, xhs_settings(settings), session_id, "可以")
    assert allowed["research"]["status"] == "needs_terms"
    assert not calls
    assert "category or use case" in allowed["reply"]
    assert repository.consent(asked["consent"]["id"])["executed_at"] is None


def test_chat_research_blocked_configuration_explains_and_shows_no_notes(
    repository, settings, monkeypatch
):
    calls = []
    monkeypatch.setattr(XiaohongshuAdapter, "research", fake_research(calls, [NOTE]))
    session = repository.create_session()
    session_id = session["id"]
    asked = handle_message(repository, settings, session_id, "帮我看看小红书上的笔记本测评")
    allowed = handle_message(repository, settings, session_id, "可以")
    assert allowed["research"]["status"] == "blocked"
    assert allowed["research"]["notes"] == []
    assert not calls
    assert "No notes are shown" in allowed["reply"]
    assert repository.consent(asked["consent"]["id"])["executed_at"] is None


def test_chat_research_login_required_reports_without_notes(repository, settings, monkeypatch):
    calls = []
    monkeypatch.setattr(
        XiaohongshuAdapter,
        "research",
        fake_research(calls, error=SourceError("login_required", "not logged in")),
    )
    session = repository.create_session()
    session_id = session["id"]
    asked = handle_message(repository, settings, session_id, "帮我看看小红书上的笔记本测评")
    allowed = handle_message(repository, xhs_settings(settings), session_id, "可以")
    assert allowed["research"]["status"] == "blocked"
    assert allowed["research"]["reason"] == "login_required"
    assert "No notes are shown" in allowed["reply"]
    assert repository.consent(asked["consent"]["id"])["executed_at"] is not None


def test_api_consent_reply_also_executes_research(settings, repository, monkeypatch):
    from worthpilot.api import create_app

    calls = []
    monkeypatch.setattr(XiaohongshuAdapter, "research", fake_research(calls, [NOTE]))
    app = create_app(xhs_settings(settings), repository)
    with TestClient(app) as client:
        session = client.post("/api/v1/sessions").json()
        created = client.post(
            f"/api/v1/sessions/{session['id']}/consents",
            json={"type": "xhs_research", "scope": {"terms": ["笔记本"]}},
        )
        assert created.status_code == 201
        reply = client.post(
            f"/api/v1/sessions/{session['id']}/consent-reply",
            json={"message": "可以"},
        )
        assert reply.status_code == 200
        payload = reply.json()
        assert payload["decision"] == "allow"
        assert payload["research"]["status"] == "collected"
        assert NOTE.source_url in payload["reply"]
        assert payload["consent"]["executed_at"] is not None
    assert calls == [("笔记本", ["笔记本"])]
