import json
from decimal import Decimal

import httpx
import pytest

from worthpilot.adapters import SourceError
from worthpilot.shop import ShopAdapter, merchant_url, variant_specs

PRODUCT_ID = "gid://shopify/p/offline-test-product"
VARIANT_ID = "gid://shopify/ProductVariant/12345"


def product():
    return {
        "id": PRODUCT_ID,
        "title": "Offline contract fixture, not a real offer",
        "variants": [
            {
                "id": VARIANT_ID,
                "price": {"amount": 59999, "currency": "USD"},
                "url": "https://merchant.example/products/laptop?variant=12345&tracking=drop",
                "seller": {"name": "Offline seller", "url": "https://merchant.example"},
                "availability": {"available": True},
                "condition": ["new"],
                "description": {"plain": "<p>Memory: 16GB</p><p>Storage: 512GB SSD</p>"},
                "options": [],
            }
        ],
    }


def envelope(document):
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "content": [{"type": "text", "text": json.dumps(document)}],
        },
    }


async def test_anonymous_search_and_exact_variant_contract(settings, shopping_request):
    calls = []

    def respond(request):
        calls.append(request)
        assert str(request.url) == "https://mcp.shop.com/"
        assert "authorization" not in request.headers
        assert request.headers["mcp-protocol-version"] == "2026-07-28"
        params = json.loads(request.content)["params"]
        assert params["arguments"]["catalog"]["context"]["currency"] == "USD"
        if params["name"] == "search_catalog":
            return httpx.Response(
                200,
                json=envelope(
                    {
                        "products": [product()],
                        "messages": [{"type": "info", "code": "price_filter_applied"}],
                    }
                ),
            )
        assert params["name"] == "get_product"
        assert params["arguments"]["catalog"]["id"] == PRODUCT_ID
        return httpx.Response(200, json=envelope({"product": product()}))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = ShopAdapter(settings.model_copy(update={"allow_shop_calls": True}), client)
        request = shopping_request.model_copy(update={"market": "SHOP_US"})
        assert await adapter.search(request) == [PRODUCT_ID]
        candidate = await adapter.details(PRODUCT_ID)
        assert candidate.offer.price == Decimal("599.99")
        assert candidate.offer.shipping is None and not candidate.offer.total_complete
        assert candidate.ram_gb == 16 and candidate.storage_gb == 512
        assert candidate.offer.variant_id == VARIANT_ID
        assert candidate.offer.url == (
            "https://merchant.example/products/laptop?variant=12345&tracking=drop"
        )
        assert candidate.offer.observed_at is not None
        assert "verified" not in candidate.source_excerpts["variant_selection"]
        assert candidate.source_excerpts["variant_selection"].startswith(
            "selected by deterministic request-aware ranking"
        )
        assert candidate.source_excerpts["ram_gb"].startswith("variant.description.plain")
        with pytest.raises(SourceError, match="ID"):
            await adapter.details("gid://shopify/p/never-searched")
        with pytest.raises(SourceError):
            await adapter.call("create_checkout", {})
        assert len(calls) == 2


@pytest.mark.parametrize(
    "url",
    [
        "https://merchant.example/checkout?variant=12345",
        "https://127.0.0.1/products/laptop?variant=12345",
        "https://merchant.example/products/laptop?variant=999",
        "https://merchant.example/products/laptop",
        "https://merchant.example/products/laptop?variant=12345&variant=12345",
        "https://other.example/products/laptop?variant=12345",
        "javascript:alert(1)",
    ],
)
def test_merchant_link_validation(url):
    assert merchant_url(url, "https://merchant.example", VARIANT_ID) is None


def test_never_infer_variant_specs_from_title_or_option_axes():
    specs, excerpts = variant_specs({"title": "32GB RAM 1TB SSD", "options": []})
    assert specs == {"ram_gb": None, "storage_gb": None} and not excerpts
    specs, excerpts = variant_specs(
        {
            "description": {"plain": "RAM: 16GB, RAM: 32GB, SSD: 512GB"},
        }
    )
    assert specs["ram_gb"] is None and specs["storage_gb"] == 512
    specs, _ = variant_specs({"options": [{"name": "RAM", "label": "16GB"}]})
    assert specs["ram_gb"] == 16


@pytest.mark.parametrize(
    "description", ["512GB - 2TB SSD", "Storage: 512GB or 2TB", "Storage: 512GB / 2TB SSD"]
)
def test_capacity_ranges_do_not_become_exact_variant_specs(description):
    specs, _ = variant_specs({"description": {"plain": description}})
    assert specs["storage_gb"] is None


@pytest.mark.parametrize(
    "status,document,code",
    [
        (401, {}, "authorization_denied"),
        (429, {}, "rate_limited"),
        (302, {}, "parse_error"),
        (200, {"error": {"message": "never leak provider text"}}, "unavailable"),
        (
            200,
            envelope({"messages": [{"type": "warning", "code": "unsupported_filter"}]}),
            "source_notice",
        ),
    ],
)
async def test_errors_not_demo_fallback(settings, status, document, code):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(status, json=document))
    ) as client:
        adapter = ShopAdapter(settings.model_copy(update={"allow_shop_calls": True}), client)
        with pytest.raises(SourceError) as caught:
            await adapter.call("search_catalog", {})
        assert caught.value.code == code
        assert "never leak" not in caught.value.message


async def test_large_response_rejected(settings):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"x" * 1_000_001))
    ) as client:
        adapter = ShopAdapter(settings.model_copy(update={"allow_shop_calls": True}), client)
        with pytest.raises(SourceError, match="1 MB"):
            await adapter.call("search_catalog", {})


def variant(variant_id, *, ram, storage, price=59999, condition=("new",), available=True):
    number = variant_id.rsplit("/", 1)[-1]
    return {
        "id": variant_id,
        "price": {"amount": price, "currency": "USD"},
        "url": f"https://merchant.example/products/laptop?variant={number}&ref=keep",
        "seller": {"name": "Offline seller", "url": "https://merchant.example"},
        "availability": {"available": available},
        "condition": list(condition),
        "description": {"plain": f"<p>Memory: {ram}GB</p><p>Storage: {storage}GB SSD</p>"},
        "options": [],
    }


def detail_envelope(variants):
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "content": [{"type": "text", "text": "not JSON; structured content takes priority"}],
            "structuredContent": {
                "product": {
                    "id": PRODUCT_ID,
                    "title": "Two-variant fixture, not a real offer",
                    "variants": variants,
                }
            },
        },
    }


async def test_structured_content_is_preferred_and_url_query_is_preserved(
    settings, shopping_request
):
    detail_calls = []

    def respond(request):
        params = json.loads(request.content)["params"]
        if params["name"] == "search_catalog":
            return httpx.Response(200, json=envelope({"products": [product()]}))
        detail_calls.append(request)
        return httpx.Response(200, json=detail_envelope([variant(VARIANT_ID, ram=16, storage=512)]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = ShopAdapter(settings.model_copy(update={"allow_shop_calls": True}), client)
        await adapter.search(shopping_request.model_copy(update={"market": "SHOP_US"}))
        candidate = await adapter.details(PRODUCT_ID)
        assert candidate.offer.price == Decimal("599.99")
        assert candidate.offer.url == (
            "https://merchant.example/products/laptop?variant=12345&ref=keep"
        )
    assert len(detail_calls) == 1


async def test_non_json_text_content_is_a_parse_error(settings):
    def respond(_):
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"content": [{"type": "text", "text": "x"}]},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = ShopAdapter(settings.model_copy(update={"allow_shop_calls": True}), client)
        with pytest.raises(SourceError) as caught:
            await adapter.call("search_catalog", {})
        assert caught.value.code == "parse_error"


async def test_request_aware_variant_selection_prefers_variant_meeting_constraints(
    settings, shopping_request
):
    wide = variant("gid://shopify/ProductVariant/1001", ram=32, storage=1024, price=89999)
    small = variant("gid://shopify/ProductVariant/1002", ram=8, storage=256, price=39999)
    unknown = variant("gid://shopify/ProductVariant/1003", ram=16, storage=512, price=49999)
    unknown["description"] = {"plain": "no capacity statements"}

    def respond(request):
        params = json.loads(request.content)["params"]
        if params["name"] == "search_catalog":
            return httpx.Response(200, json=envelope({"products": [product()]}))
        return httpx.Response(200, json=detail_envelope([small, unknown, wide]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = ShopAdapter(settings.model_copy(update={"allow_shop_calls": True}), client)
        request = shopping_request.model_copy(update={"market": "SHOP_US"})
        await adapter.search(request)
        chosen = await adapter.details(PRODUCT_ID)
        assert chosen.offer.variant_id == wide["id"]
        assert chosen.source_excerpts["variant_selection"] == (
            "selected by deterministic request-aware ranking; 3 verifiable variant(s) read"
        )

        tight = request.model_copy(update={"budget": Decimal("500.00")})
        adapter.request = tight
        fallback = await adapter.details(PRODUCT_ID)
        assert fallback.offer.variant_id == small["id"]


async def test_requested_variant_is_verified_and_mismatch_is_rejected(settings, shopping_request):
    wide = variant("gid://shopify/ProductVariant/1001", ram=32, storage=1024, price=89999)
    small = variant("gid://shopify/ProductVariant/1002", ram=8, storage=256, price=39999)

    def respond(request):
        params = json.loads(request.content)["params"]
        if params["name"] == "search_catalog":
            return httpx.Response(200, json=envelope({"products": [product()]}))
        return httpx.Response(200, json=detail_envelope([wide, small]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = ShopAdapter(settings.model_copy(update={"allow_shop_calls": True}), client)
        await adapter.search(shopping_request.model_copy(update={"market": "SHOP_US"}))
        chosen = await adapter.details(PRODUCT_ID, variant_id=small["id"])
        assert chosen.offer.variant_id == small["id"]
        assert chosen.source_excerpts["variant_selection"].startswith(
            f"requested variant {small['id']} verified"
        )
        with pytest.raises(SourceError) as caught:
            await adapter.details(PRODUCT_ID, variant_id="gid://shopify/ProductVariant/999")
        assert caught.value.code == "parse_error"
        with pytest.raises(SourceError) as caught:
            await adapter.details(PRODUCT_ID, variant_id="12345")
        assert caught.value.code == "invalid_arguments"
