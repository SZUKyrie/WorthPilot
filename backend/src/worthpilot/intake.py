"""Natural-language intake for shopping requests.

The intake layer is deterministic on purpose: intent classification, budget parsing and
constraint merging are code, not model output. It reads Chinese and English user phrases
from ``lexicon.json`` so that user-facing narrative strings in this module stay English.

Scope:
- classify intent (greeting, thanks, shopping, research, compare, timing, watch, open);
- extract budget, currency, market, budget basis, usage and soft preferences;
- merge new information into an accumulated :class:`RequestDraft`;
- ask at most one key clarification question per turn;
- resolve references such as "the first one" against the last shown candidates.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from worthpilot.categories import get_contract
from worthpilot.domain import ShoppingRequest

LEXICON_PATH = Path(__file__).with_name("lexicon.json")

Intent = Literal["greeting", "thanks", "shopping", "research", "compare", "timing", "watch", "open"]

MARKET_CURRENCY = {
    "JD_CN": "CNY",
    "PDD_CN": "CNY",
    "TAOBAO_CN": "CNY",
    "EBAY_US": "USD",
    "BESTBUY_US": "USD",
    "SHOP_US": "USD",
}

_PUNCTUATION = re.compile(r"[\s，。！？、,.!?~～…:：;；\"'“”‘’（）()]+")


@lru_cache(maxsize=1)
def lexicon() -> dict:
    return json.loads(LEXICON_PATH.read_text("utf-8"))


def _matches(text: str, term: str) -> bool:
    """Match a term; ASCII words require word boundaries, other terms are substrings."""
    term = term.lower()
    if term and term.isascii() and re.fullmatch(r"[a-z0-9 ]+", term):
        pattern = rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])"
        return re.search(pattern, text) is not None
    return term in text


def _first_match(text: str, terms: list[str]) -> str | None:
    for term in terms:
        if _matches(text, term):
            return term
    return None


class RequestDraft(BaseModel):
    """Partial shopping constraint accumulated across turns."""

    model_config = ConfigDict(extra="forbid")

    category: str = "laptop"
    market: str | None = None
    currency: Literal["USD", "CNY"] | None = None
    budget: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    budget_basis: Literal["item", "total"] | None = None
    purpose: str | None = Field(default=None, max_length=500)
    usage: list[str] = Field(default_factory=list, max_length=8)
    preferences: list[str] = Field(default_factory=list, max_length=3)
    condition: Literal["new", "any"] | None = None
    minimum_ram_gb: int | None = Field(default=None, ge=1, le=256)
    minimum_storage_gb: int | None = Field(default=None, ge=1, le=16000)
    brands: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=3
    )
    excluded_brands: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=3
    )
    include_experiences: bool = False
    experience_terms: list[str] = Field(default_factory=list, max_length=6)

    def with_updates(self, values: dict) -> RequestDraft:
        return self.model_copy(update=values)


class Extracted(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str | None = None
    market: str | None = None
    currency: Literal["USD", "CNY"] | None = None
    budget: Decimal | None = None
    budget_basis: Literal["item", "total"] | None = None
    purpose: str | None = None
    usage: list[str] = Field(default_factory=list)
    preferences: list[str] = Field(default_factory=list)
    condition: Literal["new", "any"] | None = None
    minimum_ram_gb: int | None = None
    minimum_storage_gb: int | None = None
    brands: list[str] = Field(default_factory=list)
    excluded_brands: list[str] = Field(default_factory=list)
    research: bool = False


def _cn_number(token: str) -> int | None:
    words = lexicon()
    digits = words["cn_digits"]
    units = words["cn_units"]
    total = 0
    section = 0
    number = 0
    seen = False
    last_unit: int | None = None
    for char in token:
        if char in digits:
            number = digits[char]
            seen = True
        elif char in units:
            unit = units[char]
            section += (number or 1) * unit
            number = 0
            last_unit = unit
            seen = True
        elif char == words["budget_wan"]:
            section = section + number or 1
            total += section * 10000
            section = 0
            number = 0
            last_unit = 10000
            seen = True
        else:
            return None
    if number:
        if last_unit is not None and last_unit >= 100:
            section += number * (last_unit // 10)
        else:
            section += number
    return total + section if seen else None


def _to_decimal(value: str | int | float) -> Decimal | None:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    if amount < 0 or amount > Decimal("999999999999"):
        return None
    return amount


def _parse_chinese_budget(text: str) -> Decimal | None:
    words = lexicon()
    unit_chars = "".join(words["cn_units"]) + words["budget_wan"]
    for match in re.finditer(words["chinese_number_pattern"], text):
        token = match.group()
        if not any(char in unit_chars for char in token):
            continue
        value = _cn_number(token)
        if value is not None and value > 0:
            return _to_decimal(value)
    return None


def parse_budget(text: str) -> tuple[Decimal | None, Literal["USD", "CNY"] | None]:
    lowered = text.lower()
    words = lexicon()
    amount: Decimal | None = None

    multiplier = re.search(words["budget_multiplier_pattern"], lowered)
    if multiplier:
        factor = 10000 if multiplier.group(2) in words["budget_wan_chars"] else 1000
        amount = _to_decimal(Decimal(multiplier.group(1)) * factor)
    if amount is None:
        currency_marked = re.search(words["budget_currency_pattern"], lowered)
        if currency_marked:
            raw = (currency_marked.group(1) or currency_marked.group(2)).replace(",", "")
            amount = _to_decimal(raw)
    if amount is None:
        labelled = re.search(words["budget_label_pattern"], lowered)
        if labelled:
            amount = _to_decimal(labelled.group(1).replace(",", ""))
    if amount is None:
        bounded = re.search(words["budget_bound_pattern"], lowered)
        if bounded:
            amount = _to_decimal(bounded.group(1).replace(",", ""))
    if amount is None:
        amount = _parse_chinese_budget(lowered)

    currency: Literal["USD", "CNY"] | None = None
    if _first_match(lowered, words["cny_terms"]):
        currency = "CNY"
    if _first_match(lowered, words["usd_terms"]):
        currency = "USD"
    if currency is None and any(char in lowered for char in "$¥￥"):
        currency = "USD" if "$" in lowered else "CNY"
    return amount, currency


def _parse_requirement(
    text: str,
    patterns: list[str],
    units: dict[str, int] | None,
    *,
    minimum: int,
    maximum: int,
) -> int | None:
    for pattern in patterns:
        match = re.search(pattern, text)
        if match is None:
            continue
        value = int(match.group(1))
        if units is not None:
            unit = match.group(2).lower()
            if unit not in units:
                continue
            value *= units[unit]
        if minimum <= value <= maximum:
            return value
    return None


def _parse_memory(text: str) -> int | None:
    words = lexicon()
    return _parse_requirement(text, words["ram_requirement_patterns"], None, minimum=1, maximum=256)


def _parse_storage(text: str) -> int | None:
    words = lexicon()
    return _parse_requirement(
        text,
        words["storage_requirement_patterns"],
        words["storage_requirement_units"],
        minimum=1,
        maximum=16000,
    )


def _alias_pattern(alias: str) -> str:
    lowered = alias.lower()
    if lowered.isascii() and re.fullmatch(r"[a-z0-9 ]+", lowered):
        return rf"(?<![a-z0-9]){re.escape(lowered)}(?![a-z0-9])"
    return re.escape(lowered)


def _brand_mentions(text: str) -> tuple[list[str], list[str]]:
    """Return (included, excluded) canonical brands from marker-led mentions per clause."""
    words = lexicon()
    include_markers = words["brand_include_markers"]
    exclude_markers = words["brand_exclude_markers"]
    aliases = [
        (canonical, re.compile(_alias_pattern(term)))
        for canonical, terms in words["brand_terms"].items()
        for term in terms
    ]
    status: dict[str, str] = {}
    for clause in re.split(r"[，。；;,.!?！？\n]+", text):
        if not clause.strip():
            continue
        hits = []
        for canonical, pattern in aliases:
            for match in pattern.finditer(clause):
                hits.append((match.start(), canonical))
        for start, canonical in sorted(hits):
            prefix = clause[:start]
            if _first_match(prefix, exclude_markers):
                status[canonical] = "excluded"
            elif _first_match(prefix, include_markers):
                status[canonical] = "included"
    brands = [name for name, value in status.items() if value == "included"]
    excluded = [name for name, value in status.items() if value == "excluded"]
    return brands[:3], excluded[:3]


def _first_position(text: str, terms: list[str]) -> int | None:
    best: int | None = None
    for term in terms:
        lowered = term.lower()
        if lowered.isascii() and re.fullmatch(r"[a-z0-9 ]+", lowered):
            match = re.search(rf"(?<![a-z0-9]){re.escape(lowered)}(?![a-z0-9])", text)
            position = match.start() if match else None
        else:
            found = text.find(lowered)
            position = found if found >= 0 else None
        if position is not None and (best is None or position < best):
            best = position
    return best


def _parse_condition(text: str) -> Literal["new", "any"] | None:
    words = lexicon()
    if _first_match(text, words["condition_any_accept_terms"]):
        return "any"
    if _first_match(text, words["condition_new_terms"]):
        return "new"
    position = _first_position(text, words["condition_any_terms"])
    if position is None:
        return None
    boundaries = [text.rfind(separator, 0, position) for separator in "，。；;,.!?！？\n"]
    prefix = text[max(boundaries) + 1 : position]
    if _first_match(prefix, words["condition_negation_terms"]):
        return "new"
    return "any"


def extract(message: str) -> Extracted:
    text = message.strip().lower()
    words = lexicon()
    result = Extracted()

    budget, currency = parse_budget(text)
    result.budget = budget
    result.currency = currency

    for market, terms in words["market_terms"].items():
        if _first_match(text, terms):
            result.market = market
            break
    if result.currency is None and result.market is not None:
        result.currency = MARKET_CURRENCY[result.market]

    if _first_match(text, words["total_basis_terms"]):
        result.budget_basis = "total"
    elif _first_match(text, words["item_basis_terms"]):
        result.budget_basis = "item"

    for item in words["usage"]:
        if _first_match(text, item["terms"]) and item["label"] not in result.usage:
            result.usage.append(item["label"])

    for preference, terms in words["preference_terms"].items():
        if _first_match(text, terms) and preference not in result.preferences:
            result.preferences.append(preference)

    for category, terms in words["category_terms"].items():
        if _first_match(text, terms):
            result.category = category
            break

    result.condition = _parse_condition(text)
    result.minimum_ram_gb = _parse_memory(text)
    result.minimum_storage_gb = _parse_storage(text)
    result.brands, result.excluded_brands = _brand_mentions(text)

    result.research = _first_match(text, words["research_terms"]) is not None
    return result


def classify_intent(message: str, *, has_context: bool = False) -> Intent:
    text = message.strip().lower()
    words = lexicon()
    core = _PUNCTUATION.sub(" ", text).strip()
    compact = core.replace(" ", "")
    if compact and compact in {term.lower() for term in words["greetings"]}:
        return "greeting"
    if compact and compact in {term.lower() for term in words["thanks"]}:
        return "thanks"
    if _first_match(text, words["watch_terms"]):
        return "watch"
    if _first_match(text, words["timing_terms"]):
        return "timing"
    if _first_match(text, words["research_terms"]):
        return "research"
    if _first_match(text, words["compare_terms"]):
        return "compare"
    extracted = extract(message)
    has_constraint = (
        extracted.budget is not None
        or extracted.market is not None
        or bool(extracted.usage)
        or bool(extracted.preferences)
        or extracted.category is not None
        or extracted.budget_basis is not None
        or extracted.condition is not None
        or extracted.minimum_ram_gb is not None
        or extracted.minimum_storage_gb is not None
        or bool(extracted.brands)
        or bool(extracted.excluded_brands)
    )
    if _first_match(text, words["shopping_terms"]) or has_constraint:
        return "shopping"
    if has_context and (classify_reference(message) is not None or is_ambiguous_reference(message)):
        return "shopping"
    return "open"


def is_ambiguous_reference(message: str) -> bool:
    """Return whether the message points at a shown candidate without naming which one."""
    text = message.strip().lower()
    terms = lexicon()["reference_terms"]["ambiguous_terms"]
    return any(_matches(text, term) for term in terms)


def classify_reference(message: str) -> int | None:
    """Return the zero-based candidate index referenced by the message, if any."""
    text = message.strip().lower()
    words = lexicon()
    ordinals = words["reference_ordinals"]
    match = re.search(words["reference_ordinal_pattern"], text)
    if match and match.group(1) in ordinals:
        return ordinals[match.group(1)]
    for term in words["reference_terms"]["first_terms"]:
        if _matches(text, term):
            return 0
    return None


def resolve_reference(message: str, candidates: list[str]) -> str | None:
    """Resolve "the first one" / "the previous one" against the last shown candidates.

    Returns the candidate id only when the reference is unambiguous; otherwise ``None`` so
    the caller can ask a clarifying question instead of guessing.
    """
    text = message.strip().lower()
    words = lexicon()
    index = classify_reference(message)
    if index is not None:
        return candidates[index] if 0 <= index < len(candidates) else None
    ambiguous = [
        term for term in words["reference_terms"]["ambiguous_terms"] if _matches(text, term)
    ]
    if ambiguous:
        return candidates[0] if len(candidates) == 1 else None
    return None


def _has_constraints(fields: Extracted) -> bool:
    return any(
        (
            fields.category is not None,
            fields.market is not None,
            fields.currency is not None,
            fields.budget is not None,
            fields.budget_basis is not None,
            fields.usage,
            fields.preferences,
            fields.condition is not None,
            fields.minimum_ram_gb is not None,
            fields.minimum_storage_gb is not None,
            fields.brands,
            fields.excluded_brands,
        )
    )


def merge(
    draft: RequestDraft | None,
    message: str,
    *,
    awaiting: str | None = None,
    extracted: Extracted | None = None,
) -> RequestDraft:
    """Merge a new user message into the accumulated draft without losing prior context.

    ``awaiting`` names the question the previous turn asked (see :func:`next_question_key`).
    Only when the user is answering the purpose question is free text accepted as the
    purpose, so unrelated messages such as greetings never become shopping requirements.
    ``extracted`` lets a caller pass constraints produced elsewhere (for example by the
    model); when omitted the deterministic rules are used.
    """
    base = draft.model_copy(deep=True) if draft is not None else RequestDraft()
    fields = extracted if extracted is not None else extract(message)
    updates: dict = {}
    if fields.category is not None:
        updates["category"] = fields.category
    if fields.market is not None:
        updates["market"] = fields.market
    if fields.currency is not None:
        updates["currency"] = fields.currency
    elif fields.market is not None:
        updates["currency"] = MARKET_CURRENCY[fields.market]
    if fields.budget is not None:
        updates["budget"] = fields.budget
    if fields.budget_basis is not None:
        updates["budget_basis"] = fields.budget_basis
    if fields.purpose:
        updates["purpose"] = fields.purpose[:500]
        if fields.usage:
            updates["usage"] = list(dict.fromkeys([*base.usage, *fields.usage]))[:8]
    elif fields.usage:
        usage = list(dict.fromkeys([*base.usage, *fields.usage]))[:8]
        updates["usage"] = usage
        updates["purpose"] = " and ".join(usage)[:500]
    elif awaiting == "purpose" and base.purpose is None and not _has_constraints(fields):
        cleaned = message.strip()[:500]
        if cleaned:
            updates["purpose"] = cleaned
    if fields.preferences:
        updates["preferences"] = list(dict.fromkeys([*base.preferences, *fields.preferences]))[:3]
    if fields.condition is not None:
        updates["condition"] = fields.condition
    if fields.minimum_ram_gb is not None:
        updates["minimum_ram_gb"] = fields.minimum_ram_gb
    if fields.minimum_storage_gb is not None:
        updates["minimum_storage_gb"] = fields.minimum_storage_gb
    if fields.brands or fields.excluded_brands:
        brands = list(base.brands)
        excluded = list(base.excluded_brands)
        for brand in fields.brands:
            key = brand.casefold()
            if all(item.casefold() != key for item in brands):
                brands.append(brand)
            excluded = [item for item in excluded if item.casefold() != key]
        for brand in fields.excluded_brands:
            key = brand.casefold()
            if all(item.casefold() != key for item in excluded):
                excluded.append(brand)
            brands = [item for item in brands if item.casefold() != key]
        updates["brands"] = brands[-3:]
        updates["excluded_brands"] = excluded[-3:]
    if fields.research:
        updates["include_experiences"] = True
    return base.with_updates(updates)


def next_question_key(draft: RequestDraft) -> str | None:
    """Return the key of the single most important missing field, or ``None`` when ready."""
    if not draft.usage and not draft.purpose:
        return "purpose"
    if draft.budget is None:
        return "budget"
    if draft.market is None:
        return "market"
    if draft.currency is None:
        return "currency"
    if draft.budget_basis is None:
        return "basis"
    return None


QUESTIONS = {
    "purpose": (
        "What will you mainly use it for? For example: gaming, study, office work, "
        "or video editing."
    ),
    "budget": (
        "What is your budget limit? You can say it in any currency, "
        "for example 'about 10000 CNY' or 'under 1000 USD'."
    ),
    "market": (
        "Which shopping market should I search? Options: JD_CN, PDD_CN, TAOBAO_CN, "
        "EBAY_US, BESTBUY_US, SHOP_US."
    ),
    "currency": "Which currency is your budget in: USD or CNY?",
    "basis": (
        "Should the budget apply to the listed item price or the total cost including "
        "shipping and tax?"
    ),
}


def next_question(draft: RequestDraft) -> str | None:
    """Return the single most important clarification question, or ``None`` when ready."""
    key = next_question_key(draft)
    return QUESTIONS[key] if key is not None else None


def to_request(draft: RequestDraft) -> ShoppingRequest:
    """Convert a complete draft into a validated shopping request."""
    question = next_question(draft)
    if question is not None:
        raise ValueError(f"Draft is missing required information: {question}")
    contract = get_contract(draft.category)
    allowed = contract.preferences if contract is not None else ()
    preferences = [item for item in draft.preferences if item in allowed][:3]

    def requirement_default(field: str, fallback: int) -> int:
        if contract is None:
            return fallback
        try:
            return contract.requirement(field).default
        except KeyError:
            return fallback

    minimum_ram_gb = draft.minimum_ram_gb or requirement_default("minimum_ram_gb", 16)
    minimum_storage_gb = draft.minimum_storage_gb or requirement_default("minimum_storage_gb", 512)
    try:
        return ShoppingRequest(
            category=draft.category,
            market=draft.market,
            currency=draft.currency,
            budget=draft.budget,
            budget_basis=draft.budget_basis,
            purpose=draft.purpose or "General use",
            minimum_ram_gb=minimum_ram_gb,
            minimum_storage_gb=minimum_storage_gb,
            condition=draft.condition or "new",
            brands=draft.brands,
            excluded_brands=draft.excluded_brands,
            preferences=preferences,
            include_experiences=draft.include_experiences and bool(draft.experience_terms),
            experience_terms=draft.experience_terms,
        )
    except Exception as error:  # pragma: no cover - surfaced to caller as a 4xx message
        raise ValueError(f"Draft cannot form a valid request: {error}") from error


def greeting_reply() -> str:
    return (
        "Hello! I help compare shopping options with traceable prices and evidence. "
        "Tell me what you want to buy, your budget, and how you will use it."
    )


def thanks_reply() -> str:
    return "You are welcome. Tell me if you want to compare another option or watch a price."


def default_reply() -> str:
    return (
        "I can help you choose a product, compare candidates, research public reviews, "
        "judge buying timing, or watch a price. What would you like to do?"
    )


__all__ = [
    "Intent",
    "RequestDraft",
    "classify_intent",
    "classify_reference",
    "default_reply",
    "extract",
    "greeting_reply",
    "lexicon",
    "merge",
    "next_question",
    "next_question_key",
    "parse_budget",
    "resolve_reference",
    "thanks_reply",
    "to_request",
]
