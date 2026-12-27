"""Price history and buying-timing assessment.

Thresholds (PRD F7):
- at least 30 distinct natural days of observations for the same item and source;
- effective coverage at least 0.5 (distinct days / calendar days in the observed span);
- observations from different sources are never mixed into one price series;
- when data is insufficient, only the recorded observations are shown and no strong
  buying conclusion is given.

Known promotion dates are a category-level rule and only nudge the conclusion; they
never replace the observed price history.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from worthpilot.domain import Contract

MIN_DISTINCT_DAYS = 30
MIN_COVERAGE = 0.5
PROMOTION_WINDOW_DAYS = 14

TimingGrade = Literal["buy_now", "can_buy", "wait", "strong_wait", "insufficient_information"]

GRADE_LABELS: dict[str, str] = {
    "buy_now": "Buy now",
    "can_buy": "Can buy",
    "wait": "Consider waiting",
    "strong_wait": "Strongly consider waiting",
    "insufficient_information": "Insufficient information",
}

GRADE_ORDER: tuple[TimingGrade, ...] = ("buy_now", "can_buy", "wait", "strong_wait")

PROMOTIONS: dict[str, tuple[tuple[int, int, str], ...]] = {
    "laptop": ((6, 18, "618"), (11, 11, "Double 11")),
    "phone": ((6, 18, "618"), (11, 11, "Double 11")),
    "headphone": ((6, 18, "618"), (11, 11, "Double 11")),
    "tablet": ((6, 18, "618"), (11, 11, "Double 11")),
}

THRESHOLDS = {
    "min_distinct_days": MIN_DISTINCT_DAYS,
    "min_coverage": MIN_COVERAGE,
    "promotion_window_days": PROMOTION_WINDOW_DAYS,
}


class TimingAssessment(Contract):
    grade: TimingGrade
    grade_label: str
    reason: str
    source: str
    source_item_id: str
    currency: str
    current_price: Decimal
    distinct_days: int
    window_days: int
    coverage: float
    lowest_price: Decimal | None = None
    highest_price: Decimal | None = None
    median_price: Decimal | None = None
    position: float | None = None
    promotion_label: str | None = None
    promotion_date: date | None = None
    days_to_promotion: int | None = None
    insufficient_reason: str | None = None
    observations: list[dict] = []


def _as_date(value: str | date | datetime) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(value[:10])


def _as_price(value: Decimal | str | int | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _promotion_dates(category: str) -> tuple[tuple[int, int, str], ...]:
    return PROMOTIONS.get(category, ())


def next_promotion(category: str, today: date) -> tuple[date, str] | None:
    """Return the next known promotion date on or after ``today`` for a category."""
    upcoming: list[tuple[date, str]] = []
    for month, day, label in _promotion_dates(category):
        candidate = date(today.year, month, day)
        if candidate < today:
            candidate = date(today.year + 1, month, day)
        upcoming.append((candidate, label))
    if not upcoming:
        return None
    return min(upcoming, key=lambda item: (item[0], item[1]))


def _normalize(observations: list[dict]) -> tuple[str, str, str, dict[date, Decimal]]:
    sources: set[tuple[str, str, str]] = set()
    by_day: dict[date, Decimal] = {}
    for row in observations:
        sources.add((row["source"], row["source_item_id"], row["currency"]))
        if len(sources) > 1:
            raise ValueError("Price history must not mix sources, items or currencies")
        by_day[_as_date(row["observed_on"])] = _as_price(row["price"])
    if not sources:
        raise ValueError("No observations to assess")
    source, item_id, currency = next(iter(sources))
    return source, item_id, currency, by_day


def _grade_for(position: float) -> TimingGrade:
    if position <= 0.10:
        return "buy_now"
    if position <= 0.35:
        return "can_buy"
    if position <= 0.70:
        return "wait"
    return "strong_wait"


def assess(
    observations: list[dict],
    *,
    current_price: Decimal | str | int | float,
    category: str = "laptop",
    today: date | None = None,
) -> TimingAssessment:
    """Assess buying timing for one item's same-source price history.

    ``observations`` rows need ``source``, ``source_item_id``, ``currency``, ``price``
    and ``observed_on``. Mixing sources or items raises ``ValueError``.
    """
    today = today or datetime.now().date()
    current = _as_price(current_price)
    rows = [
        {
            "observed_on": _as_date(row["observed_on"]).isoformat(),
            "price": _money(_as_price(row["price"])),
            "currency": row["currency"],
            "source": row["source"],
            "source_item_id": row["source_item_id"],
        }
        for row in observations
    ]
    if not observations:
        return TimingAssessment(
            grade="insufficient_information",
            grade_label=GRADE_LABELS["insufficient_information"],
            reason=(
                "No price observations are recorded for this item yet. "
                "Only recorded observations can support a timing conclusion."
            ),
            source="",
            source_item_id="",
            currency="",
            current_price=current,
            distinct_days=0,
            window_days=0,
            coverage=0.0,
            insufficient_reason=(
                f"Recorded on 0 distinct days; need at least {MIN_DISTINCT_DAYS} days."
            ),
            observations=[],
        )

    source, item_id, currency, by_day = _normalize(observations)
    ordered = sorted(by_day.items())
    prices = [price for _day, price in ordered]
    distinct_days = len(by_day)
    first_day, last_day = ordered[0][0], ordered[-1][0]
    window_days = (last_day - first_day).days + 1
    coverage = round(distinct_days / window_days, 4)

    base = {
        "source": source,
        "source_item_id": item_id,
        "currency": currency,
        "current_price": current,
        "distinct_days": distinct_days,
        "window_days": window_days,
        "coverage": coverage,
        "lowest_price": min(prices),
        "highest_price": max(prices),
        "median_price": _median(prices),
        "observations": rows,
    }

    missing: list[str] = []
    if distinct_days < MIN_DISTINCT_DAYS:
        missing.append(
            f"recorded on {distinct_days} distinct days; need at least {MIN_DISTINCT_DAYS}"
        )
    if coverage < MIN_COVERAGE:
        missing.append(f"coverage {coverage:.2f} is below {MIN_COVERAGE:.2f}")
    if missing:
        return TimingAssessment(
            grade="insufficient_information",
            grade_label=GRADE_LABELS["insufficient_information"],
            reason=(
                "Price history is not sufficient for a timing conclusion: "
                + "; ".join(missing)
                + ". Only the recorded observations are shown."
            ),
            insufficient_reason="; ".join(missing),
            **base,
        )

    position = round(sum(1 for price in prices if price <= current) / len(prices), 4)
    grade = _grade_for(position)
    lowest, median, highest = base["lowest_price"], base["median_price"], base["highest_price"]
    reason = (
        f"Current price {_money(current)} is at or below {position:.0%} of the "
        f"{distinct_days} recorded days (low {_money(lowest)}, median "
        f"{_money(median)}, high {_money(highest)})."
    )

    promotion = next_promotion(category, today)
    promotion_label = promotion_date = days_to_promotion = None
    if promotion is not None:
        candidate_date, label = promotion
        days = (candidate_date - today).days
        promotion_label, promotion_date, days_to_promotion = label, candidate_date, days
        if days <= PROMOTION_WINDOW_DAYS and grade in GRADE_ORDER:
            stepped = GRADE_ORDER[min(GRADE_ORDER.index(grade) + 1, len(GRADE_ORDER) - 1)]
            if stepped != grade:
                reason += (
                    f" A known promotion ({label}) is {days} days away, so the "
                    "category rule moves the conclusion one step toward waiting."
                )
                grade = stepped

    return TimingAssessment(
        grade=grade,
        grade_label=GRADE_LABELS[grade],
        reason=reason,
        position=position,
        promotion_label=promotion_label,
        promotion_date=promotion_date,
        days_to_promotion=days_to_promotion,
        **base,
    )


def _median(prices: list[Decimal]) -> Decimal:
    middle = len(prices) // 2
    if len(prices) % 2:
        return prices[middle]
    return ((prices[middle - 1] + prices[middle]) / 2).quantize(Decimal("0.01"))


__all__ = [
    "GRADE_LABELS",
    "GRADE_ORDER",
    "MIN_COVERAGE",
    "MIN_DISTINCT_DAYS",
    "PROMOTIONS",
    "PROMOTION_WINDOW_DAYS",
    "THRESHOLDS",
    "TimingAssessment",
    "TimingGrade",
    "assess",
    "next_promotion",
]
