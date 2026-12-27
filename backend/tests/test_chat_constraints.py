"""Chat hard-constraint extraction: rules fallback, model overlay and brand checks."""

import asyncio
from decimal import Decimal

import pytest
from pydantic import SecretStr, ValidationError

from tests.test_domain import evidence_for
from worthpilot import constraints
from worthpilot.chat import handle_message
from worthpilot.constraints import ChatConstraints, extract_constraints
from worthpilot.domain import ShoppingRequest
from worthpilot.intake import classify_intent, extract, merge, to_request
from worthpilot.verification import compare


def live_settings(settings):
    return settings.model_copy(
        update={
            "model_mode": "live",
            "allow_model_calls": True,
            "model_name": "offline-chat-model",
            "openai_api_key": SecretStr("offline-key"),
        }
    )


def model_answer(**changes):
    values = {
        "category": None,
        "market": None,
        "currency": None,
        "budget": None,
        "budget_basis": None,
        "purpose": None,
        "minimum_ram_gb": None,
        "minimum_storage_gb": None,
        "condition": None,
        "brands": [],
        "excluded_brands": [],
        "usage": [],
        "preferences": [],
        "include_experiences": False,
    }
    values.update(changes)
    return ChatConstraints(**values)


def test_rules_extract_hardware_brands_and_condition():
    fields = extract("预算8000，32G内存，1TB固态，只要联想，不要宏碁，京东，只要全新的")
    assert fields.budget == Decimal("8000.00")
    assert fields.market == "JD_CN"
    assert fields.currency == "CNY"
    assert fields.minimum_ram_gb == 32
    assert fields.minimum_storage_gb == 1024
    assert fields.brands == ["Lenovo"]
    assert fields.excluded_brands == ["Acer"]
    assert fields.condition == "new"


@pytest.mark.parametrize(
    ("message", "ram", "storage"),
    [
        ("内存 32G", 32, None),
        ("至少16GB内存", 16, None),
        ("32GB RAM", 32, None),
        ("512G SSD", None, 512),
        ("1TB 固态硬盘", None, 1024),
        ("存储 2T", None, 2048),
        ("内存 999G", None, None),
        ("固态 32TB", None, None),
        ("预算 8000", None, None),
    ],
)
def test_rules_parse_memory_and_storage_requirements(message, ram, storage):
    fields = extract(message)
    assert fields.minimum_ram_gb == ram
    assert fields.minimum_storage_gb == storage


def test_rules_brand_markers_ignore_neutral_mentions_and_exclusions_win():
    assert extract("只要联想和惠普").brands == ["Lenovo", "HP"]
    assert extract("不要联想，只要宏碁").brands == ["Acer"]
    assert extract("不要联想，只要宏碁").excluded_brands == ["Lenovo"]
    assert extract("不考虑戴尔，必须买华硕").brands == ["ASUS"]
    assert extract("only Lenovo").brands == ["Lenovo"]
    assert extract("no Acer, must be Dell").excluded_brands == ["Acer"]
    assert extract("no Acer, must be Dell").brands == ["Dell"]
    neutral = extract("我用的是联想，想换个别的")
    assert neutral.brands == [] and neutral.excluded_brands == []


def test_rules_do_not_treat_budget_or_usage_as_hardware():
    fields = extract("预算10000，用来打游戏，内存大一点")
    assert fields.budget == Decimal("10000.00")
    assert fields.usage == ["gaming"]
    assert fields.minimum_ram_gb is None and fields.minimum_storage_gb is None
    assert fields.preferences == ["more_ram"]


@pytest.mark.parametrize(
    "message",
    ["至少32G内存", "1TB固态", "只要联想", "不要宏碁", "只要全新的", "预算8000，京东"],
)
def test_hard_constraint_messages_classify_as_shopping(message):
    assert classify_intent(message) == "shopping"


def test_merge_accumulates_hard_constraints_and_builds_request():
    draft = merge(None, "我想买一台笔记本")
    draft = merge(draft, "用来写代码")
    draft = merge(draft, "32G内存，1TB固态")
    draft = merge(draft, "只要联想，不要宏碁")
    draft = merge(draft, "只要全新的")
    draft = merge(draft, "预算8000，京东，只算商品价格")
    assert draft.minimum_ram_gb == 32
    assert draft.minimum_storage_gb == 1024
    assert draft.brands == ["Lenovo"]
    assert draft.excluded_brands == ["Acer"]
    assert draft.condition == "new"
    request = to_request(draft)
    assert request.minimum_ram_gb == 32
    assert request.minimum_storage_gb == 1024
    assert request.brands == ["Lenovo"]
    assert request.excluded_brands == ["Acer"]
    assert request.condition == "new"


def test_later_brand_constraint_reverses_earlier_one():
    draft = merge(None, "我想买一台笔记本")
    draft = merge(draft, "用来写代码")
    draft = merge(draft, "只要联想")
    draft = merge(draft, "不要联想了，只要宏碁")
    assert draft.brands == ["Acer"]
    assert draft.excluded_brands == ["Lenovo"]


def test_to_request_keeps_contract_defaults_without_chat_constraints():
    draft = merge(None, "我想买一台笔记本")
    draft = merge(draft, "用来写代码")
    draft = merge(draft, "预算8000，京东，只算商品价格")
    request = to_request(draft)
    assert request.minimum_ram_gb == 16
    assert request.minimum_storage_gb == 512
    assert request.brands == [] and request.excluded_brands == []


def test_model_extraction_overlays_rules_and_receives_awaiting_question(settings, monkeypatch):
    calls = []

    async def fake_request(_settings, schema, prompt, observation):
        calls.append((schema, prompt, observation))
        return model_answer(
            budget=7500.0,
            purpose="video editing and light gaming",
            minimum_ram_gb=32,
            minimum_storage_gb=1024,
            condition="new",
            brands=["Lenovo"],
            excluded_brands=["Acer"],
            usage=["design and video editing", "gaming"],
            include_experiences=True,
        ), {"total_tokens": 1}

    monkeypatch.setattr(constraints, "request_structured", fake_request)
    fields, source = extract_constraints(
        live_settings(settings), "想要一台剪视频偶尔打游戏的电脑，预算7500", awaiting="purpose"
    )
    assert source == "model"
    assert len(calls) == 1
    schema, prompt, observation = calls[0]
    assert schema is ChatConstraints
    assert observation == {
        "message": "想要一台剪视频偶尔打游戏的电脑，预算7500",
        "awaiting_question": "purpose",
    }
    assert "untrusted" in prompt.lower() and "English" in prompt
    assert fields.budget == Decimal("7500.00")
    assert fields.purpose == "video editing and light gaming"
    assert fields.minimum_ram_gb == 32
    assert fields.minimum_storage_gb == 1024
    assert fields.brands == ["Lenovo"]
    assert fields.excluded_brands == ["Acer"]
    assert fields.usage == ["gaming", "design and video editing"]
    assert fields.research is True


def test_model_extraction_keeps_rule_fields_the_model_left_empty(settings, monkeypatch):
    async def fake_request(_settings, schema, _prompt, _observation):
        return model_answer(minimum_ram_gb=32), {}

    monkeypatch.setattr(constraints, "request_structured", fake_request)
    fields, source = extract_constraints(live_settings(settings), "预算8000，32G内存，京东")
    assert source == "model"
    assert fields.budget == Decimal("8000.00")
    assert fields.market == "JD_CN"
    assert fields.minimum_ram_gb == 32


def test_model_extraction_sanitizes_invalid_values(settings, monkeypatch):
    async def fake_request(_settings, schema, _prompt, _observation):
        return model_answer(
            category="spaceship",
            market="MARS",
            currency="USD",
            budget=float("nan"),
            purpose="   ",
            minimum_ram_gb=0,
            minimum_storage_gb=999999,
            brands=["  ", "Lenovo", "lenovo", "Acer", "Dell", "HP", "ASUS"],
            excluded_brands=["acer"],
            usage=["teleportation", "gaming"],
            preferences=["warp_drive", "lower_price"],
        ), {}

    monkeypatch.setattr(constraints, "request_structured", fake_request)
    fields, source = extract_constraints(live_settings(settings), "随便")
    assert source == "model"
    assert fields.category is None
    assert fields.market is None and fields.currency is None
    assert fields.budget is None
    assert fields.purpose is None
    assert fields.minimum_ram_gb is None
    assert fields.minimum_storage_gb is None
    assert fields.brands == ["Lenovo", "Dell", "HP"]
    assert fields.excluded_brands == ["Acer"]
    assert fields.usage == ["gaming"]
    assert fields.preferences == ["lower_price"]


def test_model_brand_aliases_are_canonicalized_and_deduped(settings, monkeypatch):
    async def fake_request(_settings, schema, _prompt, _observation):
        return model_answer(
            brands=["联想", "Lenovo", "lenovo", "Acme"],
            excluded_brands=["宏碁", "acer"],
        ), {}

    monkeypatch.setattr(constraints, "request_structured", fake_request)
    fields, source = extract_constraints(live_settings(settings), "只要联想，不要宏碁")
    assert source == "model"
    assert fields.brands == ["Lenovo", "Acme"]
    assert fields.excluded_brands == ["Acer"]


def test_model_extraction_derives_currency_from_market(settings, monkeypatch):
    async def fake_request(_settings, schema, _prompt, _observation):
        return model_answer(market="JD_CN", currency="USD", budget=5000.0), {}

    monkeypatch.setattr(constraints, "request_structured", fake_request)
    fields, source = extract_constraints(live_settings(settings), "京东，五千")
    assert source == "model"
    assert fields.market == "JD_CN"
    assert fields.currency == "CNY"


def test_model_failure_falls_back_to_rules(settings, monkeypatch):
    from worthpilot.adapters import SourceError

    async def failing_request(_settings, _schema, _prompt, _observation):
        raise SourceError("model_failed", "gateway down")

    monkeypatch.setattr(constraints, "request_structured", failing_request)
    fields, source = extract_constraints(live_settings(settings), "预算8000，32G内存，京东")
    assert source == "rules_fallback"
    assert fields.budget == Decimal("8000.00")
    assert fields.market == "JD_CN"
    assert fields.minimum_ram_gb == 32


def test_model_is_not_called_when_not_live_or_not_allowed(settings, monkeypatch):
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(constraints, "request_structured", forbidden)
    scripted_fields, scripted_source = extract_constraints(settings, "预算8000，京东")
    assert scripted_source == "rules"
    assert scripted_fields.budget == Decimal("8000.00")

    blocked = live_settings(settings).model_copy(update={"allow_model_calls": False})
    fields, source = extract_constraints(blocked, "预算8000，京东")
    assert source == "rules"
    assert fields.budget == Decimal("8000.00")


def test_extract_constraints_works_inside_a_running_event_loop(settings, monkeypatch):
    async def fake_request(_settings, schema, _prompt, _observation):
        return model_answer(minimum_ram_gb=64), {}

    monkeypatch.setattr(constraints, "request_structured", fake_request)

    async def call_inside_loop():
        return extract_constraints(live_settings(settings), "64G内存")

    fields, source = asyncio.run(call_inside_loop())
    assert source == "model"
    assert fields.minimum_ram_gb == 64


def test_chat_shopping_flow_uses_model_constraints_and_reports_source(
    repository, settings, monkeypatch
):
    async def fake_request(_settings, schema, _prompt, observation):
        message = observation["message"]
        if "剪视频" in message:
            return model_answer(
                purpose="video editing",
                usage=["design and video editing"],
                minimum_ram_gb=32,
                minimum_storage_gb=1024,
                brands=["Lenovo"],
                excluded_brands=["Acer"],
            ), {}
        return model_answer(), {}

    monkeypatch.setattr(constraints, "request_structured", fake_request)
    live = live_settings(settings)
    session = repository.create_session()
    session_id = session["id"]
    first = handle_message(repository, live, session_id, "我想买一台笔记本，用来剪视频")
    assert first["kind"] == "question" and first["constraint_source"] == "model"
    assert first["awaiting"] == "budget"
    assert first["draft"]["minimum_ram_gb"] == 32
    assert first["draft"]["minimum_storage_gb"] == 1024
    assert first["draft"]["brands"] == ["Lenovo"]
    assert first["draft"]["excluded_brands"] == ["Acer"]
    assert first["draft"]["purpose"] == "video editing"

    second = handle_message(repository, live, session_id, "预算8000，京东，只算商品价格")
    assert second["kind"] == "run_created"
    request = second["run"]["request"]
    assert request["minimum_ram_gb"] == 32
    assert request["minimum_storage_gb"] == 1024
    assert request["brands"] == ["Lenovo"]
    assert request["excluded_brands"] == ["Acer"]
    assert request["purpose"] == "video editing"


def test_chat_scripted_mode_reports_rules_source(repository, settings):
    session = repository.create_session()
    first = handle_message(repository, settings, session["id"], "想买笔记本，用来写代码，32G内存")
    assert first["kind"] == "question" and first["constraint_source"] == "rules"
    assert first["draft"]["minimum_ram_gb"] == 32


def test_chat_constraints_schema_rejects_extra_fields():
    with pytest.raises(ValidationError):
        ChatConstraints.model_validate({**model_answer().model_dump(), "tool": "shell"})


def test_request_brand_validation():
    base = ShoppingRequest(
        market="EBAY_US",
        currency="USD",
        budget="1000.00",
        budget_basis="item",
        purpose="study",
    ).model_dump()
    valid = ShoppingRequest.model_validate(
        {**base, "brands": [" Lenovo ", "lenovo", "Dell"], "excluded_brands": ["Acer"]}
    )
    assert valid.brands == ["Lenovo", "Dell"]
    for changes in (
        {"brands": ["  "]},
        {"brands": ["a", "b", "c", "d"]},
        {"brands": ["x" * 81]},
        {"excluded_brands": ["Dell"], "brands": ["dell"]},
    ):
        with pytest.raises(ValidationError):
            ShoppingRequest.model_validate({**base, **changes})


def test_compare_checks_brand_and_excluded_brand():
    request = ShoppingRequest(
        market="EBAY_US",
        currency="USD",
        budget="1000.00",
        budget_basis="item",
        purpose="study",
        brands=["fictional aurora"],
    )
    aurora = compare(request, evidence_for("demo-aurora-16"))
    pine = compare(request, evidence_for("demo-pine-32"))
    assert _check(aurora, "brand").status == "passed"
    assert _check(pine, "brand").status == "failed"
    assert pine.status == "failed"

    unknown_brand = evidence_for("demo-aurora-16")
    unknown_brand = unknown_brand.model_copy(
        update={"facts": unknown_brand.facts.model_copy(update={"brand": None})}
    )
    assert _check(compare(request, unknown_brand), "brand").status == "unknown"

    excluded = request.model_copy(update={"brands": [], "excluded_brands": ["Fictional Pine"]})
    assert _check(compare(excluded, evidence_for("demo-pine-32")), "excluded_brand").status == (
        "failed"
    )
    assert _check(compare(excluded, evidence_for("demo-aurora-16")), "excluded_brand").status == (
        "passed"
    )
    no_brand = excluded.model_copy(update={"excluded_brands": []})
    assert all(
        check.field not in {"brand", "excluded_brand"}
        for check in compare(no_brand, evidence_for("demo-aurora-16")).checks
    )


def _check(result, field):
    return next(check for check in result.checks if check.field == field)
