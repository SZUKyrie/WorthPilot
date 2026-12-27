from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from worthpilot.adapters import DemoAdapter
from worthpilot.domain import Evidence, Offer, ShoppingRequest, utcnow
from worthpilot.neutrality import (
    AFFILIATE_NOTE,
    AFFILIATE_SOURCES,
    affiliate_disclosure,
    assert_neutral,
    is_affiliate,
    ranking_fields,
)
from worthpilot.verification import compare, rank


def candidate(source="shop_catalog", price="800.00"):
    candidate = next(iter(DemoAdapter().items.values())).model_copy(deep=True)
    candidate.offer = candidate.offer.model_copy(
        update={"source": source, "price": Decimal(price), "source_item_id": f"{source}-1"}
    )
    return candidate


def comparison_for(source="shop_catalog", price="800.00"):
    candidate = next(iter(DemoAdapter().items.values())).model_copy(deep=True)
    candidate.offer = candidate.offer.model_copy(
        update={"source": source, "price": Decimal(price), "source_item_id": f"{source}-1"}
    )
    evidence = Evidence(
        evidence_id=f"evidence-{source}",
        owner_id="local-user",
        run_id="test-run",
        source_kind="shop_public_catalog",
        source_entity_id=candidate.offer.source_item_id,
        source_url=None,
        collected_at=utcnow(),
        expires_at=utcnow() + timedelta(minutes=15),
        market="EBAY_US",
        data_mode="live",
        tool_execution_id="test-tool",
        facts=candidate,
        summary="Catalog data",
    )
    request = ShoppingRequest(
        market="EBAY_US",
        currency="USD",
        budget=Decimal("1000.00"),
        budget_basis="item",
        purpose="Programming",
        minimum_ram_gb=1,
        minimum_storage_gb=1,
        condition="any",
    )
    return compare(request, evidence)


def test_affiliate_sources_are_disclosed_and_others_are_not():
    for source in AFFILIATE_SOURCES:
        assert is_affiliate(source)
        assert affiliate_disclosure(source) == AFFILIATE_NOTE
    for source in ("shop_catalog", "ebay_browse", "synthetic_catalog", "bestbuy_products"):
        assert not is_affiliate(source)
        assert affiliate_disclosure(source) is None


def test_comparison_carries_candidate_level_disclosure():
    assert comparison_for("jd_union").affiliate_disclosure == AFFILIATE_NOTE
    assert comparison_for("shop_catalog").affiliate_disclosure is None


def test_offer_cannot_store_commission_data():
    with pytest.raises(ValidationError):
        Offer(
            source="jd_union",
            source_item_id="1",
            market="JD_CN",
            currency="CNY",
            price="100",
            commission="5",
        )
    with pytest.raises(ValidationError):
        Offer(
            source="jd_union",
            source_item_id="1",
            market="JD_CN",
            currency="CNY",
            price="100",
            commission_rate="0.05",
        )


def test_ranking_is_blind_to_affiliate_status():
    request = ShoppingRequest(
        market="EBAY_US",
        currency="USD",
        budget=Decimal("1000.00"),
        budget_basis="item",
        purpose="Programming",
        minimum_ram_gb=1,
        minimum_storage_gb=1,
        condition="any",
    )
    cheap_affiliate = comparison_for("jd_union", price="700.00")
    expensive_plain = comparison_for("ebay_browse", price="900.00")
    cheap_affiliate.candidate.candidate_id = "candidate-affiliate"
    expensive_plain.candidate.candidate_id = "candidate-plain"
    assert rank(request, [expensive_plain, cheap_affiliate]) == [
        "candidate-affiliate",
        "candidate-plain",
    ]


def test_ranking_fields_are_an_explicit_allowlist():
    assert ranking_fields() == (
        "offer.price",
        "known_subtotal",
        "candidate_id",
        "spec.ram_gb",
        "spec.storage_gb",
    )


def test_assert_neutral_rejects_commission_attributes():
    offer = SimpleNamespace(commission=Decimal("1"))
    fake = SimpleNamespace(candidate=SimpleNamespace(offer=offer))
    with pytest.raises(ValueError, match="Commission data"):
        assert_neutral([fake])
    fake_rate = SimpleNamespace(
        candidate=SimpleNamespace(offer=SimpleNamespace(commission_rate="0.1"))
    )
    with pytest.raises(ValueError, match="Commission data"):
        assert_neutral([fake_rate])
    assert_neutral([comparison_for("jd_union")])
