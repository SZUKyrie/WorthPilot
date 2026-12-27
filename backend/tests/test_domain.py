from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from worthpilot.adapters import DemoAdapter
from worthpilot.domain import Evidence, ShoppingRequest, utcnow
from worthpilot.verification import compare, rank


def evidence_for(candidate_id="demo-aurora-16"):
    candidate = DemoAdapter().items[candidate_id].model_copy(deep=True)
    return Evidence(
        evidence_id="test-evidence",
        owner_id="local-user",
        run_id="test-run",
        source_kind="synthetic",
        source_entity_id=candidate.offer.source_item_id,
        source_url=None,
        collected_at=utcnow(),
        expires_at=utcnow() + timedelta(minutes=15),
        market="EBAY_US",
        data_mode="demo",
        tool_execution_id="test-tool",
        facts=candidate,
        summary="合成测试数据",
    )


def test_clarification_never_guesses_currency_or_market():
    request = ShoppingRequest(purpose="编程", budget="1000")
    assert request.market is None and request.currency is None
    assert len(request.clarifications()) == 3


@pytest.mark.parametrize(
    "changes",
    [
        {"budget": "NaN"},
        {"budget": "-1"},
        {"budget": "1.001"},
        {"minimum_ram_gb": 0},
        {"currency": "CNY"},
        {"owner_id": "attacker"},
        {"preferences": ["arbitrary_tool"]},
    ],
)
def test_request_rejects_unbounded_or_unsupported_fields(shopping_request, changes):
    with pytest.raises(ValidationError):
        ShoppingRequest.model_validate({**shopping_request.model_dump(), **changes})


@pytest.mark.parametrize(
    ("candidate_id", "expected"),
    [
        ("demo-aurora-16", "passed"),
        ("demo-aurora-8", "failed"),
        ("demo-orbit-used", "failed"),
        ("demo-pine-32", "passed"),
        ("demo-mist-unknown", "unknown"),
        ("demo-summit-32", "failed"),
    ],
)
def test_three_way_checks(shopping_request, candidate_id, expected):
    assert compare(shopping_request, evidence_for(candidate_id)).status == expected


def test_decimal_exact_budget_and_unknown_fees(shopping_request):
    evidence = evidence_for()
    evidence.facts.offer.price = Decimal("0.10")
    evidence.facts.offer.shipping = Decimal("0.20")
    evidence.facts.offer.tax = Decimal("0.00")
    evidence.facts.offer.other_fees = Decimal("0.00")
    request = shopping_request.model_copy(
        update={"budget": Decimal("0.30"), "budget_basis": "total"}
    )
    assert compare(request, evidence).status == "passed"
    assert evidence.facts.offer.known_subtotal == Decimal("0.30")
    evidence.facts.offer.shipping = None
    result = compare(request, evidence)
    assert result.status == "unknown"
    assert result.total_complete is False
    assert any("Unknown does not mean zero" in check.reason for check in result.checks)


def test_known_subtotal_can_fail_even_with_missing_fees(shopping_request):
    request = shopping_request.model_copy(
        update={"budget": Decimal("700"), "budget_basis": "total"}
    )
    assert compare(request, evidence_for()).status == "failed"


def test_currency_mismatch_is_not_ranked(shopping_request):
    evidence = evidence_for()
    evidence.facts.offer.currency = "CNY"
    result = compare(shopping_request, evidence)
    assert result.status == "failed"
    assert rank(shopping_request, [result]) == []


def test_expired_evidence_never_passes(shopping_request):
    evidence = evidence_for()
    evidence.expires_at = utcnow() - timedelta(seconds=1)
    assert compare(shopping_request, evidence).status == "unknown"


def test_preferences_only_rank_eligible_candidates(shopping_request):
    evidence = [evidence_for(candidate_id) for candidate_id in DemoAdapter().items]
    comparisons = [compare(shopping_request, item) for item in evidence]
    assert rank(shopping_request, comparisons) == ["demo-aurora-16", "demo-pine-32"]
    request = shopping_request.model_copy(update={"preferences": ["more_ram"]})
    assert rank(request, comparisons) == ["demo-pine-32", "demo-aurora-16"]
