import asyncio

import pytest
from sqlalchemy import select

from tests.conftest import submit_run
from worthpilot.chat import AMBIGUOUS_REFERENCE_REPLY, MAX_MESSAGE_LENGTH, handle_message
from worthpilot.memory import MemoryStore
from worthpilot.persistence import Run
from worthpilot.pipeline import execute_run


@pytest.fixture
def memory(tmp_path, repository):
    store = MemoryStore(f"sqlite:///{tmp_path / 'memory.sqlite3'}", owner_id=repository.owner_id)
    yield store
    store.close()


def _waiting_run(repository, settings, request, code, session_id):
    run = submit_run(repository, settings, request, session_id=session_id, key=f"waiting-{code}")
    with repository.transaction() as database:
        row = database.scalar(select(Run).where(Run.id == run["id"]))
        row.status = "waiting_for_input"
        row.error = {"code": code, "message": "Waiting for the user"}
    return repository.run(run["id"])


def test_greeting_thanks_and_default_replies(repository, settings):
    session = repository.create_session()
    hello = handle_message(repository, settings, session["id"], " 你好 ")
    assert hello["kind"] == "reply" and hello["reply"].startswith("Hello!")
    thanks = handle_message(repository, settings, session["id"], "谢谢")
    assert thanks["kind"] == "reply" and "welcome" in thanks["reply"]
    unknown = handle_message(repository, settings, session["id"], "hello there")
    assert unknown["kind"] == "reply" and "can help you choose" in unknown["reply"]
    assert repository.session(session["id"])["runs"] == []


def test_watch_timing_and_compare_intents_reply_without_creating_runs(repository, settings):
    session = repository.create_session()
    watch = handle_message(repository, settings, session["id"], "降价提醒我")
    assert watch["kind"] == "reply" and "watch" in watch["reply"].lower()
    timing = handle_message(repository, settings, session["id"], "值得买吗")
    assert timing["kind"] == "reply" and "price history" in timing["reply"]
    compare = handle_message(repository, settings, session["id"], "对比一下")
    assert compare["kind"] == "reply" and "side by side" in compare["reply"]
    assert repository.session(session["id"])["runs"] == []


def test_message_validation(repository, settings):
    session = repository.create_session()
    with pytest.raises(ValueError):
        handle_message(repository, settings, session["id"], "   ")
    with pytest.raises(ValueError):
        handle_message(repository, settings, session["id"], "x" * (MAX_MESSAGE_LENGTH + 1))


def test_shopping_flow_asks_one_question_per_turn_then_creates_run(repository, settings):
    session = repository.create_session()
    session_id = session["id"]
    first = handle_message(repository, settings, session_id, "我想买一台笔记本")
    assert first["kind"] == "question" and first["awaiting"] == "purpose"
    assert repository.draft(session_id)["awaiting"] == "purpose"

    second = handle_message(repository, settings, session_id, "用来写代码")
    assert second["awaiting"] == "budget"
    third = handle_message(repository, settings, session_id, "预算6000元")
    assert third["awaiting"] == "market"
    fourth = handle_message(repository, settings, session_id, "京东")
    assert fourth["awaiting"] == "basis"
    fifth = handle_message(repository, settings, session_id, "只算商品价格")
    assert fifth["kind"] == "run_created" and fifth["duplicate"] is False
    assert fifth["run"]["status"] == "queued"
    assert repository.draft(session_id) is None

    runs = repository.session(session_id)["runs"]
    assert len(runs) == 1
    request = runs[0]["request"]
    assert request["category"] == "laptop"
    assert request["market"] == "JD_CN"
    assert request["currency"] == "CNY"
    assert request["budget"] == "6000.00"
    assert request["budget_basis"] == "item"
    assert request["purpose"] == "programming"


def test_completing_the_same_draft_again_returns_the_existing_run(repository, settings):
    session = repository.create_session()
    session_id = session["id"]
    messages = ["我想买一台笔记本", "用来写代码", "预算6000元", "京东", "只算商品价格"]
    for message in messages:
        created = handle_message(repository, settings, session_id, message)
    assert created["kind"] == "run_created" and created["duplicate"] is False
    for message in messages:
        repeated = handle_message(repository, settings, session_id, message)
    assert repeated["kind"] == "run_created" and repeated["duplicate"] is True
    assert repeated["run"]["id"] == created["run"]["id"]
    assert len(repository.session(session_id)["runs"]) == 1


def test_research_requests_consent_and_ambiguous_reply_stays_pending(repository, settings):
    session = repository.create_session()
    session_id = session["id"]
    asked = handle_message(repository, settings, session_id, "帮我看看小红书上的测评")
    assert asked["kind"] == "consent_requested"
    assert asked["consent"]["status"] == "pending"
    assert asked["consent"]["type"] == "xhs_research"

    ambiguous = handle_message(repository, settings, session_id, "嗯")
    assert ambiguous["kind"] == "consent" and ambiguous["decision"] == "ambiguous"
    assert repository.consent(asked["consent"]["id"])["status"] == "pending"

    allowed = handle_message(repository, settings, session_id, "可以")
    assert allowed["kind"] == "consent" and allowed["decision"] == "allow"
    done = repository.consent(asked["consent"]["id"])
    assert done["status"] == "granted" and done["decision_source"] == "reply"


def test_research_denial_is_recorded(repository, settings):
    session = repository.create_session()
    session_id = session["id"]
    asked = handle_message(repository, settings, session_id, "帮我看看小红书上的测评")
    denied = handle_message(repository, settings, session_id, "不可以")
    assert denied["kind"] == "consent" and denied["decision"] == "deny"
    assert repository.consent(asked["consent"]["id"])["status"] == "denied"
    assert handle_message(repository, settings, session_id, "可以")["kind"] != "consent"


def test_memory_records_durable_facts_and_skips_budgets(repository, settings, memory):
    session = repository.create_session()
    session_id = session["id"]
    budget = handle_message(repository, settings, session_id, "预算 5000 元", memory_store=memory)
    assert "memories_created" not in budget
    assert memory.list() == []

    one_off = handle_message(
        repository, settings, session_id, "帮我买一台笔记本", memory_store=memory
    )
    assert "memories_created" not in one_off
    assert memory.list() == []

    durable = handle_message(
        repository, settings, session_id, "我有一台 MacBook Pro", memory_store=memory
    )
    assert [row["kind"] for row in durable["memories_created"]] == ["owned_device"]
    assert "memory_suggestions" not in durable

    inferred = handle_message(repository, settings, session_id, "我喜欢便宜的", memory_store=memory)
    suggestions = inferred["memory_suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["source"] == "inferred"
    assert suggestions[0]["status"] == "pending_confirmation"
    assert suggestions[0]["confidence"] < 1


def test_without_memory_store_nothing_is_remembered(repository, settings, tmp_path):
    session = repository.create_session()
    result = handle_message(
        repository, settings, session["id"], "我有一台 MacBook Pro", memory_store=None
    )
    assert "memories_created" not in result
    store = MemoryStore(f"sqlite:///{tmp_path / 'memory.sqlite3'}", owner_id=repository.owner_id)
    try:
        assert store.list() == []
    finally:
        store.close()


def test_waiting_clarification_run_resumes_with_the_answer(repository, settings, shopping_request):
    session = repository.create_session()
    run = _waiting_run(
        repository, settings, shopping_request, "clarification_required", session["id"]
    )
    result = handle_message(repository, settings, session["id"], "主要是编程和看视频")
    assert result["kind"] == "run_action"
    assert result["run"]["id"] == run["id"]
    assert result["run"]["status"] == "queued"
    actions = repository.pending_actions(run["id"])
    assert len(actions) == 1 and actions[0]["kind"] == "clarification_answered"
    assert actions[0]["answers"] == "主要是编程和看视频"


def test_waiting_authorization_run_requires_an_explicit_reply(
    repository, settings, shopping_request
):
    session = repository.create_session()
    run = _waiting_run(
        repository, settings, shopping_request, "user_action_required", session["id"]
    )
    unclear = handle_message(repository, settings, session["id"], "嗯")
    assert unclear["kind"] == "reply" and "Reply yes to confirm" in unclear["reply"]
    assert repository.run(run["id"])["status"] == "waiting_for_input"

    paused = handle_message(repository, settings, session["id"], "不行")
    assert paused["kind"] == "reply" and "stays paused" in paused["reply"]
    assert repository.pending_actions(run["id"]) == []
    assert repository.run(run["id"])["status"] == "waiting_for_input"

    confirmed = handle_message(repository, settings, session["id"], "可以")
    assert confirmed["kind"] == "run_action"
    assert confirmed["run"]["status"] == "queued"
    actions = repository.pending_actions(run["id"])
    assert [action["kind"] for action in actions] == ["authorization_confirmed"]


def test_reference_replies_quote_the_stored_candidate(repository, settings, shopping_request):
    session = repository.create_session()
    session_id = session["id"]
    created = submit_run(repository, settings, shopping_request, session_id=session_id)
    asyncio.run(execute_run(repository, settings, repository.claim()))
    report = repository.run(created["id"])["report"]
    recommended = report["recommended_ids"]
    assert len(recommended) >= 2

    first = handle_message(repository, settings, session_id, "第一个")
    assert first["kind"] == "reference"
    assert first["candidate_id"] == recommended[0]
    assert "synthetic_catalog" in first["reply"]

    second = handle_message(repository, settings, session_id, "第二款")
    assert second["kind"] == "reference" and second["candidate_id"] == recommended[1]

    ambiguous = handle_message(repository, settings, session_id, "刚才那个")
    assert ambiguous["kind"] == "reply"
    assert ambiguous["reply"] == AMBIGUOUS_REFERENCE_REPLY

    missing = handle_message(repository, settings, session_id, "第五款")
    assert missing["kind"] == "reply" and missing["reply"] == AMBIGUOUS_REFERENCE_REPLY
