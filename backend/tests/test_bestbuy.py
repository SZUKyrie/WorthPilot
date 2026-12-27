from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from worthpilot.adapters import SourceError
from worthpilot.bestbuy import (
    BESTBUY_ENDPOINT,
    BestBuyAdapter,
    BestBuyConfig,
    bestbuy_product_url,
    bestbuy_sku,
    condition_name,
    product_specs,
)


@pytest.fixture
def bestbuy_config():
    return BestBuyConfig(
        api_key=SecretStr("offline-key"),
        allow_calls=True,
        access_approved=True,
        storage_approved=True,
    )


@pytest.fixture
def bestbuy_request(shopping_request):
    return shopping_request.model_copy(update={"market": "BESTBUY_US", "currency": "USD"})


def sku_row(**changes):
    return {"sku": 123456, "name": "Lenovo IdeaPad Slim 3 15.6 inch Laptop", **changes}


def product(**changes):
    return {
        "sku": 123456,
        "name": 'Lenovo IdeaPad Slim 3 15.6" Laptop 16GB Memory 512GB SSD',
        "salePrice": 499.99,
        "regularPrice": 599.99,
        "url": "https://www.bestbuy.com/site/lenovo-ideapad-slim-3/123456.p?skuId=123456",
        "condition": "new",
        "manufacturer": "Lenovo",
        "modelNumber": "82XQ0002US",
        "onlineAvailability": True,
        "details": [
            {"name": "RAM", "value": "16 gigabytes"},
            {"name": "Total Storage Capacity", "value": "512 gigabytes"},
        ],
        **changes,
    }


def query_of(request):
    return {key: values[0] for key, values in parse_qs(request.url.query.decode()).items()}


async def test_search_and_details_use_documented_endpoints(bestbuy_config, bestbuy_request):
    calls = []

    def respond(request):
        calls.append(request)
        assert request.method == "GET"
        assert str(request.url).startswith(BESTBUY_ENDPOINT)
        query = query_of(request)
        assert query["format"] == "json" and query["apiKey"] == "offline-key"
        if len(calls) == 1:
            assert request.url.path == "/v1/products(search=laptop&salePrice<=1000.00)"
            assert query["show"] == "sku,name" and query["pageSize"] == "6" and query["page"] == "1"
            return httpx.Response(200, json={"products": [sku_row()], "total": 1})
        assert request.url.path == "/v1/products/123456.json"
        assert "details" in query["show"] and "salePrice" in query["show"]
        assert "pageSize" not in query
        return httpx.Response(200, json=product())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        assert adapter.health()["status"] == "configured_not_verified"
        assert await adapter.search(bestbuy_request) == ["123456"]
        candidate = await adapter.details("123456")
        assert candidate.offer.source == "bestbuy_products"
        assert candidate.offer.market == "BESTBUY_US" and candidate.offer.currency == "USD"
        assert candidate.offer.price == Decimal("499.99")
        assert candidate.offer.source_item_id == candidate.offer.variant_id == "123456"
        assert candidate.offer.url == (
            "https://www.bestbuy.com/site/lenovo-ideapad-slim-3/123456.p?skuId=123456"
        )
        assert candidate.offer.available is True and candidate.offer.shipping is None
        assert candidate.condition == "new" and candidate.brand == "Lenovo"
        assert candidate.model == "82XQ0002US"
        assert candidate.ram_gb == 16 and candidate.storage_gb == 512
        assert candidate.field_sources["offer.price"] == "salePrice"
        assert candidate.source_excerpts["offer.price"] == "salePrice=499.99"
        assert adapter.search_view[0]["id"] == "123456"
        assert len(calls) == adapter.http_attempts == 2
        with pytest.raises(SourceError, match="this search's candidates"):
            await adapter.details("999999")
        assert len(calls) == 2


async def test_no_budget_filter_when_budget_is_not_item_basis(bestbuy_config, bestbuy_request):
    request = bestbuy_request.model_copy(update={"budget": None})
    seen = []

    def respond(http_request):
        seen.append(http_request.url.path)
        return httpx.Response(200, json={"products": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        assert await adapter.search(request) == []
    assert seen == ["/v1/products(search=laptop)"]


@pytest.mark.parametrize("field", ["allow_calls", "access_approved", "storage_approved"])
async def test_authorization_gates_do_not_issue_network_requests(
    bestbuy_config, bestbuy_request, field
):
    config = bestbuy_config.model_copy(update={field: False})

    def forbidden(_):
        pytest.fail("Blocked configuration must not make HTTP requests")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        adapter = BestBuyAdapter(config, client)
        assert adapter.health()["status"] == "blocked"
        with pytest.raises(SourceError) as caught:
            await adapter.search(bestbuy_request)
        assert caught.value.code == "authorization_denied" and adapter.http_attempts == 0


async def test_missing_api_key_blocks_without_network(bestbuy_request):
    config = BestBuyConfig(
        api_key=SecretStr(""), allow_calls=True, access_approved=True, storage_approved=True
    )

    def forbidden(_):
        pytest.fail("Blocked configuration must not make HTTP requests")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        adapter = BestBuyAdapter(config, client)
        assert adapter.health()["status"] == "blocked"
        with pytest.raises(SourceError) as caught:
            await adapter.search(bestbuy_request)
        assert caught.value.code == "authorization_denied" and adapter.http_attempts == 0


def test_api_key_is_not_serialized(bestbuy_config):
    config = bestbuy_config.model_copy(update={"api_key": SecretStr("explicit-bestbuy-key")})
    assert config.api_key.get_secret_value() == "explicit-bestbuy-key"
    assert "explicit-bestbuy-key" not in repr(config) + config.model_dump_json()
    assert "api_key" not in config.model_dump()


@pytest.mark.parametrize(
    "value",
    [
        "http://www.bestbuy.com/site/lenovo/123456.p",
        "https://www.bestbuy.com.evil/site/lenovo/123456.p",
        "https://www.bestbuy.com/site/lenovo/123456.p#fragment",
        "https://www.bestbuy.com/site/lenovo/123456.p?skuId=999999",
        "https://www.bestbuy.com/site/lenovo/123456.p?ref=evil",
        "https://www.bestbuy.com/site/lenovo/123456.p?skuId=123456&ref=evil",
        "https://www.bestbuy.com:8443/site/lenovo/123456.p",
        "https://user@www.bestbuy.com/site/lenovo/123456.p",
        "https://www.bestbuy.com/site/lenovo/123456.p\n",
        "https://www.bestbuy.com/site/lenovo/123456.html",
        "https://www.bestbuy.com/site/lenovo/123456",
        "https://www.bestbuy.com/site/lenovo/123456.p/extra",
        "javascript:alert(1)",
        None,
    ],
)
def test_unsafe_links_rejected(value):
    assert bestbuy_product_url(value, "123456") is None


def test_link_normalization_without_fetching_page():
    for value in (
        "https://www.bestbuy.com/site/lenovo/123456.p",
        "https://www.bestbuy.com/site/lenovo/123456.p?skuId=123456",
        "https://bestbuy.com/site/lenovo/123456.p",
    ):
        assert bestbuy_product_url(value, "123456") == (
            "https://www.bestbuy.com/site/lenovo/123456.p?skuId=123456"
            if "?" in value
            else "https://www.bestbuy.com/site/lenovo/123456.p"
        )


@pytest.mark.parametrize(
    "status,document,code",
    [
        (400, {}, "invalid_arguments"),
        (401, {}, "authorization_denied"),
        (403, {}, "authorization_denied"),
        (404, {}, "no_match"),
        (429, {}, "rate_limited"),
        (302, {}, "authorization_denied"),
        (500, {}, "unavailable"),
        (503, {}, "unavailable"),
        (418, {}, "parse_error"),
        (200, [], "parse_error"),
        (200, {"products": "invalid"}, "parse_error"),
        (200, {"products": [{"name": "no sku"}]}, "parse_error"),
        (200, {"products": [{"sku": "not-a-sku"}]}, "parse_error"),
        (200, {"products": [{"sku": True}]}, "parse_error"),
        (200, {"products": [{"sku": 0}]}, "parse_error"),
    ],
)
async def test_provider_errors_are_bounded_and_sanitized(
    bestbuy_config, bestbuy_request, status, document, code
):
    async with httpx.AsyncClient(
        follow_redirects=True,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                status, json=document, headers={"Location": "https://evil.invalid"}
            )
        ),
    ) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(bestbuy_request)
        assert caught.value.code == code
        assert adapter.http_attempts == 1


async def test_duplicate_skus_are_listed_once_and_keys_follow_documented_shape(
    bestbuy_config, bestbuy_request
):
    products = [sku_row(sku=123456), sku_row(sku=123456, name="Duplicate")]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"products": products}))
    ) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        assert await adapter.search(bestbuy_request) == ["123456"]
        assert [entry["id"] for entry in adapter.search_view] == ["123456"]


async def test_no_matches_and_http_budget(bestbuy_config, bestbuy_request):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"products": []}))
    ) as client:
        adapter = BestBuyAdapter(bestbuy_config.model_copy(update={"max_http_requests": 1}), client)
        assert await adapter.search(bestbuy_request) == []
        with pytest.raises(SourceError) as caught:
            await adapter.search(bestbuy_request)
        assert caught.value.code == "budget_exhausted" and adapter.http_attempts == 1


@pytest.mark.parametrize("amount", [None, True, -1, 1.001, "499.99", 10**13, 1e20, "NaN"])
async def test_invalid_or_missing_price_is_rejected(bestbuy_config, bestbuy_request, amount):
    calls = []

    def respond(_):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, json={"products": [sku_row()]})
        return httpx.Response(200, json=product(salePrice=amount))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        await adapter.search(bestbuy_request)
        with pytest.raises(SourceError) as caught:
            await adapter.details("123456")
        assert caught.value.code == "evidence_insufficient"


async def test_price_restriction_blocks_listed_price(bestbuy_config, bestbuy_request):
    calls = []

    def respond(_):
        calls.append(1)
        return httpx.Response(
            200,
            json={"products": [sku_row()]} if len(calls) == 1 else product(priceRestriction="MAP"),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        await adapter.search(bestbuy_request)
        with pytest.raises(SourceError) as caught:
            await adapter.details("123456")
        assert caught.value.code == "evidence_insufficient"


async def test_detail_identity_must_match(bestbuy_config, bestbuy_request):
    calls = []

    def respond(_):
        calls.append(1)
        return httpx.Response(
            200,
            json={"products": [sku_row()]} if len(calls) == 1 else product(sku=654321),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        await adapter.search(bestbuy_request)
        with pytest.raises(SourceError) as caught:
            await adapter.details("123456")
        assert caught.value.code == "parse_error"


@pytest.mark.parametrize("content", [b"x" * 1_000_001, b"not-json", b"[" * 30 + b"]" * 30])
async def test_response_size_and_depth_limits(bestbuy_config, bestbuy_request, content):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=content))
    ) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(bestbuy_request)
        assert caught.value.code == "parse_error"


async def test_network_timeout_no_retry(bestbuy_config, bestbuy_request):
    def timeout(request):
        raise httpx.ReadTimeout("never expose request secret", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(bestbuy_request)
        assert caught.value.code == "timeout"
        assert "offline-key" not in str(caught.value) and adapter.http_attempts == 1


async def test_invalid_market_and_keyword_rejected_locally(
    bestbuy_config, bestbuy_request, shopping_request
):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("No network"))
    ) as client:
        adapter = BestBuyAdapter(bestbuy_config, client)
        with pytest.raises(SourceError):
            await adapter.search(shopping_request)
        for query in ("", "https://bestbuy.com", "x" * 201, "bad\nquery", "笔记本电脑"):
            with pytest.raises(SourceError):
                await adapter.search(bestbuy_request, query)
        assert adapter.http_attempts == 0


def test_condition_mapping():
    assert condition_name("new") == "new"
    assert condition_name("New") == "new"
    assert condition_name("Certified Refurbished") == "refurbished"
    assert condition_name("refurbished") == "refurbished"
    assert condition_name("Pre-Owned") == "used"
    assert condition_name("Open Box") == "used"
    assert condition_name("unknown value") == "unknown"
    assert condition_name(None) == "unknown"


def test_product_specs_prefer_structured_details():
    facts, sources, excerpts = product_specs(
        product(
            name="Laptop 32GB Memory 1TB SSD",
            details=[
                {"name": "Installed RAM", "value": "16 GB"},
                {"name": "Solid State Drive Capacity", "value": "512 gigabytes"},
            ],
        )
    )
    assert facts == {"ram_gb": 16, "storage_gb": 512}
    assert sources == {
        "ram_gb": "details.Installed RAM",
        "storage_gb": "details.Solid State Drive Capacity",
    }
    assert excerpts["ram_gb"].startswith("details[Installed RAM]")
    assert excerpts["storage_gb"].startswith("details[Solid State Drive Capacity]")


def test_product_specs_fall_back_to_title_only_when_detail_missing():
    facts, sources, _ = product_specs(
        product(details=[], name="Acer Aspire 3 16GB Memory 512GB SSD Laptop")
    )
    assert facts == {"ram_gb": 16, "storage_gb": 512}
    assert sources == {"ram_gb": "name", "storage_gb": "name"}


def test_product_specs_conflicting_values_stay_unset():
    facts, sources, excerpts = product_specs(
        product(
            details=[
                {"name": "RAM", "value": "8 GB"},
                {"name": "Memory", "value": "16 GB"},
                {"name": "Storage Capacity", "value": "512 GB"},
            ]
        )
    )
    assert facts == {"ram_gb": None, "storage_gb": 512}
    assert "ram_gb" not in sources and "ram_gb" not in excerpts


def test_product_specs_rejects_invalid_details_shape():
    with pytest.raises(SourceError):
        product_specs(product(details="invalid"))


def test_restore_search_validates_market_and_identity(bestbuy_request):
    adapter = BestBuyAdapter(BestBuyConfig(), None)
    adapter.restore_search(["123456"], bestbuy_request)
    assert adapter.allowed_ids == {"123456"}
    with pytest.raises(SourceError):
        adapter.restore_search(["0123"], bestbuy_request)
    with pytest.raises(SourceError):
        adapter.restore_search(["123456"], bestbuy_request.model_copy(update={"market": "EBAY_US"}))
    assert bestbuy_sku(123456) == "123456" and bestbuy_sku("123456") == "123456"
    assert bestbuy_sku("") is None and bestbuy_sku(None) is None
