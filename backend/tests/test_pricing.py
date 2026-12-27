from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from worthpilot.persistence import Repository
from worthpilot.pricing import (
    GRADE_LABELS,
    MIN_COVERAGE,
    MIN_DISTINCT_DAYS,
    assess,
    next_promotion,
)


def observation(day, price, *, source="jd_union", item="sku-1", currency="CNY"):
    return {
        "source": source,
        "source_item_id": item,
        "currency": currency,
        "price": price,
        "observed_on": day,
    }


def daily_series(count=30, start=date(2026, 1, 1), base=100, step=1):
    return [
        observation(start + timedelta(days=index), base + index * step) for index in range(count)
    ]


def test_empty_history_is_insufficient_information():
    result = assess([], current_price="1000", today=date(2026, 1, 15))
    assert result.grade == "insufficient_information"
    assert result.grade_label == GRADE_LABELS["insufficient_information"]
    assert result.distinct_days == 0
    assert result.observations == []
    assert result.lowest_price is None
    assert "No price observations" in result.reason


def test_fewer_than_30_distinct_days_is_insufficient():
    rows = daily_series(count=MIN_DISTINCT_DAYS - 1)
    result = assess(rows, current_price="100", today=date(2026, 1, 15))
    assert result.grade == "insufficient_information"
    assert result.distinct_days == MIN_DISTINCT_DAYS - 1
    assert "need at least 30" in result.insufficient_reason
    assert result.observations  # existing records are still shown


def test_coverage_below_half_is_insufficient():
    start = date(2026, 1, 1)
    rows = [
        observation(start + timedelta(days=index * 3), 100 + index)
        for index in range(MIN_DISTINCT_DAYS)
    ]
    result = assess(rows, current_price="100", today=date(2026, 1, 15))
    assert result.distinct_days == MIN_DISTINCT_DAYS
    assert result.coverage < MIN_COVERAGE
    assert result.grade == "insufficient_information"
    assert "coverage" in result.insufficient_reason


def test_unique_days_count_once_when_duplicate_days_are_given():
    rows = daily_series(count=30)
    rows += [observation(rows[0]["observed_on"], 99)]
    result = assess(rows, current_price="100", today=date(2026, 1, 15))
    assert result.distinct_days == 30
    assert result.window_days == 30
    assert result.coverage == 1.0


@pytest.mark.parametrize(
    ("current", "grade"),
    [
        ("100", "buy_now"),
        ("105", "can_buy"),
        ("115", "wait"),
        ("125", "strong_wait"),
    ],
)
def test_grade_follows_price_position_in_history(current, grade):
    rows = daily_series(count=30, base=100, step=1)
    result = assess(rows, current_price=current, today=date(2026, 1, 15))
    assert result.grade == grade
    assert result.grade_label == GRADE_LABELS[grade]
    assert result.lowest_price == Decimal("100.00")
    assert result.highest_price == Decimal("129.00")
    assert result.distinct_days == 30
    assert result.window_days == 30
    assert result.coverage == 1.0
    assert 0.0 <= result.position <= 1.0


def test_median_handles_even_day_counts():
    rows = daily_series(count=30, base=100, step=1)
    result = assess(rows, current_price="115", today=date(2026, 1, 15))
    assert result.median_price == Decimal("114.50")


def test_mixing_sources_or_items_is_rejected():
    rows = daily_series(count=30)
    mixed_source = rows + [observation("2026-01-31", 100, source="ebay_browse")]
    with pytest.raises(ValueError, match="must not mix sources"):
        assess(mixed_source, current_price="100", today=date(2026, 1, 15))
    mixed_item = rows + [observation("2026-01-31", 100, item="sku-2")]
    with pytest.raises(ValueError, match="must not mix sources"):
        assess(mixed_item, current_price="100", today=date(2026, 1, 15))


def test_next_promotion_wraps_to_next_year():
    assert next_promotion("laptop", date(2026, 6, 18)) == (date(2026, 6, 18), "618")
    assert next_promotion("laptop", date(2026, 6, 19)) == (date(2026, 11, 11), "Double 11")
    assert next_promotion("laptop", date(2026, 11, 12)) == (date(2027, 6, 18), "618")
    assert next_promotion("unknown-category", date(2026, 1, 1)) is None


def test_near_promotion_moves_grade_one_step_toward_waiting():
    rows = daily_series(count=30, base=100, step=1)
    before = assess(rows, current_price="105", today=date(2026, 6, 1))
    assert before.grade == "can_buy"
    assert before.promotion_label == "618"
    assert before.days_to_promotion == 17
    assert "promotion" not in before.reason

    after = assess(rows, current_price="105", today=date(2026, 6, 10))
    assert after.grade == "wait"
    assert after.promotion_label == "618"
    assert after.promotion_date == date(2026, 6, 18)
    assert after.days_to_promotion == 8
    assert "promotion" in after.reason

    cheap = assess(rows, current_price="100", today=date(2026, 6, 10))
    assert cheap.grade == "can_buy"


def test_assessment_reason_is_english_narrative():
    import re

    rows = daily_series(count=30, base=100, step=1)
    for current in ("100", "105", "115", "125"):
        result = assess(rows, current_price=current, today=date(2026, 1, 15))
        assert not re.search(r"[㐀-鿿，。；：！？、（）【】「」“”‘’]", result.reason)


def test_repository_records_and_upserts_daily_observation(repository):
    session = repository.create_session()
    assert session
    first = repository.record_price(
        source="jd_union",
        source_item_id="sku-1",
        market="JD_CN",
        currency="CNY",
        price="5999",
        observed_on="2026-01-01",
        observed_at="2026-01-01T08:00:00+00:00",
        title="Laptop A",
    )
    assert first["price"] == "5999.00"
    assert "owner_id" not in first
    updated = repository.record_price(
        source="jd_union",
        source_item_id="sku-1",
        market="JD_CN",
        currency="CNY",
        price="5799",
        observed_on="2026-01-01",
        observed_at="2026-01-01T12:00:00+00:00",
    )
    stale = repository.record_price(
        source="jd_union",
        source_item_id="sku-1",
        market="JD_CN",
        currency="CNY",
        price="1",
        observed_on="2026-01-01",
        observed_at="2026-01-01T06:00:00+00:00",
    )
    assert updated["id"] == first["id"]
    assert stale["price"] == "5799.00"
    assert len(repository.price_observations("jd_union", "sku-1")) == 1
    assert repository.price_observations("jd_union", "sku-1")[0]["price"] == "5799.00"


def test_resource_series_and_timing_are_owner_scoped(settings):
    from worthpilot.persistence import migrate

    migrate(settings.database_url)
    owner = Repository(settings.database_url, owner_id="owner-a")
    other = Repository(settings.database_url, owner_id="owner-b")
    try:
        start = date(2026, 1, 1)
        for index in range(30):
            day = (start + timedelta(days=index)).isoformat()
            owner.record_price(
                source="jd_union",
                source_item_id="sku-1",
                market="JD_CN",
                currency="CNY",
                price=str(100 + index),
                observed_on=day,
                observed_at=f"{day}T08:00:00+00:00",
            )
        rows = owner.price_observations("jd_union", "sku-1")
        assert len(rows) == 30
        series = owner.price_series()
        assert series[0]["distinct_days"] == 30
        assert series[0]["lowest_price"] == "100.00"
        assert series[0]["highest_price"] == "129.00"
        assessment = owner.timing("jd_union", "sku-1", "100", today=date(2026, 1, 15))
        assert assessment["grade"] == "buy_now"
        assert assessment["distinct_days"] == 30

        assert other.price_observations("jd_union", "sku-1") == []
        assert other.price_series() == []
        assert other.timing("jd_union", "sku-1", "100")["grade"] == ("insufficient_information")
    finally:
        owner.engine.dispose()
        other.engine.dispose()


def test_price_api_records_history_and_returns_timing(app):
    with TestClient(app) as client:
        start = date(2026, 1, 1)
        for index in range(30):
            response = client.post(
                "/api/v1/prices/observations",
                json={
                    "source": "jd_union",
                    "source_item_id": "sku-1",
                    "market": "JD_CN",
                    "currency": "CNY",
                    "price": str(100 + index),
                    "observed_on": (start + timedelta(days=index)).isoformat(),
                    "title": "Laptop A",
                },
            )
            assert response.status_code == 201
        history = client.get(
            "/api/v1/prices/history",
            params={"source": "jd_union", "source_item_id": "sku-1"},
        )
        assert history.status_code == 200
        assert len(history.json()["observations"]) == 30
        series = client.get("/api/v1/prices")
        assert series.status_code == 200
        assert series.json()["series"][0]["source_item_id"] == "sku-1"
        timing = client.get(
            "/api/v1/prices/timing",
            params={
                "source": "jd_union",
                "source_item_id": "sku-1",
                "current_price": "101",
            },
        )
        assert timing.status_code == 200
        body = timing.json()
        assert body["grade"] in {"buy_now", "can_buy"}
        assert body["distinct_days"] == 30
        invalid = client.post(
            "/api/v1/prices/observations",
            json={
                "source": "jd_union",
                "source_item_id": "sku-1",
                "market": "JD_CN",
                "currency": "EUR",
                "price": "100",
            },
        )
        assert invalid.status_code == 422


def test_demo_finish_does_not_record_synthetic_prices(repository, settings):
    import asyncio

    from tests.conftest import submit_run
    from worthpilot.pipeline import execute_run

    created = submit_run(repository, settings, _request())
    asyncio.run(execute_run(repository, settings, repository.claim()))
    assert repository.run(created["id"])["report"]["comparisons"]
    assert repository.price_series() == []


def test_live_finish_records_report_prices(repository, settings):
    import asyncio

    from tests.conftest import submit_run
    from worthpilot.domain import DecisionReport
    from worthpilot.pipeline import execute_run

    created = submit_run(repository, settings, _request(), key="live-history-0001")
    asyncio.run(execute_run(repository, settings, repository.claim()))
    demo_report = DecisionReport.model_validate(repository.run(created["id"])["report"])
    live_report = demo_report.model_copy(update={"data_mode": "live"})

    second = submit_run(repository, settings, _request(), key="live-history-0002")
    claimed = repository.claim()
    assert claimed is not None
    repository.finish(second["id"], claimed["claim_token"], "succeeded", live_report)

    series = repository.price_series()
    assert series
    first_offer = live_report.comparisons[0].candidate.offer
    same_item = [
        comparison
        for comparison in live_report.comparisons
        if comparison.candidate.offer.source == first_offer.source
        and comparison.candidate.offer.source_item_id == first_offer.source_item_id
    ]
    latest = max(same_item, key=lambda comparison: comparison.collected_at)
    rows = repository.price_observations(first_offer.source, first_offer.source_item_id)
    assert len(rows) == 1
    assert rows[0]["price"] == f"{latest.candidate.offer.price:.2f}"
    assert rows[0]["run_id"] == second["id"]
    assert rows[0]["observed_on"] == latest.collected_at.date().isoformat()


def _request():
    from worthpilot.domain import ShoppingRequest

    return ShoppingRequest(
        market="EBAY_US",
        currency="USD",
        budget="1000.00",
        budget_basis="item",
        purpose="Programming",
        minimum_ram_gb=16,
        minimum_storage_gb=512,
        condition="new",
    )
