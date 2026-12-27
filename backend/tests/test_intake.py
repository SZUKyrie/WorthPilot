import re
from decimal import Decimal

import pytest

from worthpilot.intake import (
    RequestDraft,
    classify_intent,
    default_reply,
    extract,
    greeting_reply,
    merge,
    next_question,
    parse_budget,
    resolve_reference,
    thanks_reply,
    to_request,
)


def amount(value):
    return Decimal(value).quantize(Decimal("0.01"))


def question_count(text):
    return text.count("?") + text.count("？")


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("你好", "greeting"),
        ("Hello!", "greeting"),
        ("早上好", "greeting"),
        ("谢谢", "thanks"),
        ("thanks", "thanks"),
        ("我想买电脑", "shopping"),
        ("预算一万，想买电脑", "shopping"),
        ("游戏，1w", "shopping"),
        ("预算 1000，想买降噪蓝牙耳机，通勤用", "shopping"),
        ("帮我查一下小红书，第一款用着怎么样", "research"),
        ("这款现在能买吗，还是等等？", "timing"),
        ("降价到 8000 提醒我", "watch"),
        ("对比一下这两款", "compare"),
        ("今天天气不错", "open"),
    ],
)
def test_intent_classification(message, intent):
    assert classify_intent(message) == intent


def test_greetings_do_not_create_shopping_requirements():
    assert classify_intent("你好") == "greeting"
    draft = merge(None, "你好")
    assert draft.budget is None
    assert draft.usage == []
    assert draft.market is None
    assert next_question(draft) is None or "budget" not in next_question(draft)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("1w", Decimal("10000.00")),
        ("预算1w", Decimal("10000.00")),
        ("一万左右", Decimal("10000.00")),
        ("七千以内", Decimal("7000.00")),
        ("预算 1000", Decimal("1000.00")),
        ("1000元", Decimal("1000.00")),
        ("1000美元", Decimal("1000.00")),
        ("$999", Decimal("999.00")),
        ("两千五", Decimal("2500.00")),
        ("1.5万", Decimal("15000.00")),
        ("8k", Decimal("8000.00")),
    ],
)
def test_budget_parsing(message, expected):
    parsed, _currency = parse_budget(message)
    assert parsed == expected


def test_budget_currency_detection():
    assert parse_budget("预算一万，想买电脑") == (amount("10000"), None)
    assert parse_budget("1000美元") == (amount("1000"), "USD")
    assert parse_budget("$1500") == (amount("1500"), "USD")
    assert parse_budget("8000元") == (amount("8000"), "CNY")
    assert parse_budget("你好")[0] is None


def test_merge_inherits_category_and_accumulates_budget_and_usage():
    first = merge(None, "我想买电脑")
    assert first.category == "laptop"
    assert first.budget is None
    follow_up = merge(first, "游戏，1w")
    assert follow_up.category == "laptop"
    assert follow_up.usage == ["gaming"]
    assert follow_up.budget == amount("10000")
    assert follow_up.purpose == "gaming"
    assert follow_up.market is None


def test_single_question_per_turn_until_ready():
    draft = merge(None, "我想买电脑")
    question = next_question(draft)
    assert question is not None and question_count(question) == 1
    assert "use it for" in question

    draft = merge(draft, "游戏，1w")
    question = next_question(draft)
    assert question is not None and question_count(question) == 1
    assert "market" in question.lower()

    draft = merge(draft, "京东")
    assert draft.market == "JD_CN"
    assert draft.currency == "CNY"
    question = next_question(draft)
    assert question is not None and question_count(question) == 1
    assert "listed item price" in question

    draft = merge(draft, "到手价")
    assert draft.budget_basis == "total"
    assert next_question(draft) is None
    request = to_request(draft)
    assert request.category == "laptop"
    assert request.market == "JD_CN"
    assert request.currency == "CNY"
    assert request.budget == amount("10000")
    assert request.budget_basis == "total"
    assert request.purpose == "gaming"
    assert request.minimum_ram_gb == 16
    assert request.minimum_storage_gb == 512


def test_extract_usage_and_preferences_never_change_hard_constraints():
    fields = extract("预算8000，打游戏，要内存大一点，京东")
    assert fields.budget == amount("8000")
    assert fields.market == "JD_CN"
    assert fields.currency == "CNY"
    assert fields.usage == ["gaming"]
    assert fields.preferences == ["more_ram"]
    draft = merge(None, "预算8000，打游戏，要内存大一点，京东")
    assert draft.budget_basis is None
    draft = merge(draft, "到手价")
    request = to_request(draft)
    assert request.minimum_ram_gb == 16
    assert request.minimum_storage_gb == 512
    assert request.preferences == ["more_ram"]


def test_extract_rejects_unrelated_category_and_blocks_until_supported_category():
    fields = extract("想买降噪蓝牙耳机，预算1000")
    assert fields.category == "headphone"
    draft = merge(None, "想买降噪蓝牙耳机，预算1000")
    assert draft.category == "headphone"
    assert draft.purpose is None
    assert draft.budget == amount("1000")


def test_resolve_reference_only_when_unambiguous():
    assert resolve_reference("第一款用着怎么样", ["A", "B", "C"]) == "A"
    assert resolve_reference("第二款怎么样", ["A", "B"]) == "B"
    assert resolve_reference("第五款怎么样", ["A", "B"]) is None
    assert resolve_reference("第一款怎么样", []) is None
    assert resolve_reference("刚才那个怎么样", ["A"]) == "A"
    assert resolve_reference("刚才那个怎么样", ["A", "B"]) is None
    assert resolve_reference("对比一下这两款", ["A", "B"]) is None


def test_to_request_requires_a_complete_draft():
    draft = RequestDraft()
    with pytest.raises(ValueError, match="missing required information"):
        to_request(draft)


def test_default_replies_are_english():
    for text in (greeting_reply(), thanks_reply(), default_reply()):
        assert text
        assert not re.search(r"[㐀-鿿]", text)
