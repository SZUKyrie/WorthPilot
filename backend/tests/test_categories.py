import pytest
from pydantic import ValidationError

from tests.conftest import submit_run
from worthpilot.categories import (
    CATEGORY_CONTRACTS,
    category_blockers,
    default_query,
    get_contract,
    search_term,
    supported_categories,
)
from worthpilot.domain import ShoppingRequest
from worthpilot.pipeline import execute_run
from worthpilot.verification import compare


def test_laptop_contract_defines_requirements_preferences_and_search_terms():
    laptop = get_contract("laptop")
    assert laptop is not None and laptop.category == "laptop"
    assert supported_categories() == ["laptop"]
    assert [
        (item.request_field, item.candidate_field, item.default) for item in laptop.requirements
    ] == [
        ("minimum_ram_gb", "ram_gb", 16),
        ("minimum_storage_gb", "storage_gb", 512),
    ]
    assert {item.preference for item in laptop.requirements} == {"more_ram", "more_storage"}
    assert laptop.preferences == ("lower_price", "more_ram", "more_storage")
    assert search_term(laptop, "JD_CN") == "笔记本电脑"
    assert search_term(laptop, "EBAY_US") == "laptop"
    assert search_term(laptop, "SHOP_US") == "laptop"
    assert search_term(laptop, None) == "laptop"


def test_default_query_is_identical_to_previous_laptop_query(shopping_request):
    assert default_query(shopping_request) == "laptop"
    assert default_query(shopping_request.model_copy(update={"market": "JD_CN"})) == "笔记本电脑"


def test_unknown_category_validates_but_is_explicitly_blocked():
    request = ShoppingRequest(purpose="Call family", category="phone")
    assert request.category == "phone"
    assert get_contract("phone") is None
    assert category_blockers("laptop") == []
    blockers = category_blockers("phone")
    assert blockers == [
        "Product category 'phone' is not supported yet; supported categories: laptop"
    ]
    assert "phone" in blockers[0] and "laptop" in blockers[0]


@pytest.mark.parametrize("category", ["", "LAPTOP", "laptop' OR 1=1 --", "x" * 33, "phone 1"])
def test_invalid_category_identifiers_are_rejected(category):
    with pytest.raises(ValidationError):
        ShoppingRequest(purpose="Shopping", category=category)


def test_unknown_category_still_rejects_unsupported_preferences():
    with pytest.raises(ValidationError):
        ShoppingRequest(purpose="Shopping", category="phone", preferences=["arbitrary_tool"])
    assert (
        ShoppingRequest(purpose="Shopping", category="phone", preferences=["more_ram"]).category
        == "phone"
    )


def test_unknown_category_run_is_persisted_as_blocked(repository, settings, shopping_request):
    request = shopping_request.model_copy(update={"category": "phone"})
    run = submit_run(repository, settings, request)
    assert run["status"] == "blocked"
    assert run["error"]["code"] == "configuration_blocked"
    assert "phone" in run["error"]["message"] and "not supported" in run["error"]["message"]
    assert repository.claim() is None


async def test_unknown_category_never_executes_or_collects_evidence(
    repository, settings, shopping_request
):
    from worthpilot.persistence import Run

    run = submit_run(repository, settings, shopping_request)
    with repository.transaction() as database:
        row = database.get(Run, run["id"])
        row.request = {**row.request, "category": "phone"}
    await execute_run(repository, settings, repository.claim())
    result = repository.run(run["id"])
    assert result["status"] == "blocked"
    assert result["error"]["code"] == "configuration_blocked"
    assert "not supported" in result["error"]["message"]
    assert result["tool_calls"] == 0 and result["model_calls"] == 0
    assert repository.evidence(run["id"]) == []


def test_compare_rejects_unsupported_category(shopping_request):
    from datetime import timedelta

    from worthpilot.adapters import DemoAdapter
    from worthpilot.domain import Evidence, utcnow

    candidate = DemoAdapter().items["demo-aurora-16"].model_copy(deep=True)
    evidence = Evidence(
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
        summary="测试数据",
    )
    request = shopping_request.model_copy(update={"category": "phone"})
    with pytest.raises(ValueError):
        compare(request, evidence)


def test_registry_is_extensible():
    assert set(CATEGORY_CONTRACTS) == {"laptop"}
    assert CATEGORY_CONTRACTS["laptop"] is get_contract("laptop")
