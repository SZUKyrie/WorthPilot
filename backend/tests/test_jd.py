import hashlib
import json
from datetime import datetime
from decimal import Decimal
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from worthpilot.adapters import SourceError
from worthpilot.jd import (
    JD_ENDPOINT,
    JD_METHOD,
    JD_RESPONSE,
    JdAdapter,
    JdConfig,
    jd_product_url,
    jd_signature,
)


@pytest.fixture
def jd_config(monkeypatch):
    monkeypatch.setenv("JD_TEST_APP_KEY", "offline-key")
    monkeypatch.setenv("JD_TEST_APP_SECRET", "offline-secret")
    return JdConfig(
        endpoint=JD_ENDPOINT,
        app_key_env="JD_TEST_APP_KEY",
        app_secret_env="JD_TEST_APP_SECRET",
        allow_calls=True,
        access_approved=True,
        scene2_approved=True,
        storage_approved=True,
    )


@pytest.fixture
def jd_request(shopping_request):
    return shopping_request.model_copy(update={"market": "JD_CN", "currency": "CNY"})


def goods(**changes):
    return {
        "materialUrl": "item.jd.com/123456789.html",
        "itemId": "union-opaque-id-not-a-sku",
        "skuName": "离线构造测试标题 32GB 内存 2TB SSD 全新",
        "brandName": "离线测试品牌",
        "priceInfo": {"price": "5999.90", "lowestPrice": "4999.00"},
        "shopInfo": {"shopName": "离线测试店铺"},
        "skuBaseInfo": {"stockState": 1, "isFreeShipping": 1},
        **changes,
    }


def envelope(rows=None, code="200", encoded=False):
    result = {"code": code, "data": [goods()] if rows is None else rows}
    return {JD_RESPONSE: {"code": "0", "queryResult": json.dumps(result) if encoded else result}}


def test_signature_matches_documented_utf8_sorting():
    parameters = {"b": "中文", "a": "1", "sign": "old"}
    expected = (
        hashlib.md5("secreta1b中文secret".encode(), usedforsecurity=False).hexdigest().upper()
    )
    assert jd_signature(parameters, "secret") == expected


async def test_signed_search_and_fresh_exact_sku_details(jd_config, jd_request):
    calls = []

    def respond(request):
        calls.append(request)
        assert request.method == "POST" and str(request.url) == JD_ENDPOINT
        assert not request.url.query and "authorization" not in request.headers
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        assert form["method"] == JD_METHOD and form["v"] == "1.0"
        assert "access_token" not in form and "param_json" not in form
        assert form["sign"] == jd_signature(form, "offline-secret")
        timestamp = datetime.strptime(form["timestamp"], "%Y-%m-%d %H:%M:%S")
        assert (
            abs(
                (
                    datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None) - timestamp
                ).total_seconds()
            )
            < 10
        )
        arguments = json.loads(form["360buy_param_json"])
        if len(calls) == 1:
            assert arguments == {
                "goodsReqDTO": {
                    "sceneId": 2,
                    "keyword": "测试笔记本",
                    "pageIndex": 1,
                    "pageSize": 6,
                }
            }
            return httpx.Response(200, json=envelope())
        assert arguments == {"goodsReqDTO": {"sceneId": 2, "skuIds": [123456789]}}
        return httpx.Response(200, json=envelope(encoded=True))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = JdAdapter(jd_config, client)
        assert adapter.health()["status"] == "configured_not_verified"
        assert await adapter.search(jd_request, "测试笔记本") == ["123456789"]
        candidate = await adapter.details("123456789")
        assert candidate.offer.source == "jd_union" and candidate.offer.market == "JD_CN"
        assert candidate.offer.currency == "CNY" and candidate.offer.price == Decimal("5999.90")
        assert candidate.offer.source_item_id == candidate.offer.variant_id == "123456789"
        assert candidate.offer.url == "https://item.jd.com/123456789.html"
        assert candidate.offer.available is None and candidate.offer.shipping is None
        assert candidate.offer.tax is None and candidate.offer.other_fees is None
        assert candidate.condition == "unknown" and candidate.model is None
        assert candidate.cpu is None and candidate.ram_gb is None and candidate.storage_gb is None
        assert candidate.field_sources["offer.price"] == "queryResult.data.priceInfo.price"
        assert candidate.source_excerpts["offer.price"] == "priceInfo.price=5999.90"
        assert adapter.search_view[0]["id"] == "123456789"
        assert "specification evidence" in adapter.search_view[0]["notice"]
        assert len(calls) == adapter.http_attempts == 2
        with pytest.raises(SourceError, match="this search's candidates"):
            await adapter.details("987654321")
        assert len(calls) == 2


@pytest.mark.parametrize(
    "field",
    [
        "endpoint",
        "allow_calls",
        "access_approved",
        "scene2_approved",
        "storage_approved",
        "app_key",
        "app_secret",
    ],
)
async def test_authorization_gates_do_not_issue_network_requests(jd_config, jd_request, field):
    value = None if field == "endpoint" else SecretStr("") if field.startswith("app_") else False
    config = jd_config.model_copy(update={field: value})

    def forbidden(_):
        pytest.fail("Blocked configuration must not make HTTP requests")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        adapter = JdAdapter(config, client)
        assert adapter.health()["status"] == "blocked"
        with pytest.raises(SourceError) as caught:
            await adapter.search(jd_request)
        assert caught.value.code == "authorization_denied" and adapter.http_attempts == 0


def test_explicit_secrets_override_environment_and_are_not_serialized(jd_config):
    config = jd_config.model_copy(
        update={"app_key": SecretStr("explicit-key"), "app_secret": SecretStr("explicit-secret")}
    )
    assert config.credential("app_key") == "explicit-key"
    assert config.credential("app_secret") == "explicit-secret"
    assert "explicit-secret" not in repr(config) + config.model_dump_json()


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://api.jd.com/routerjson",
        "https://api.jd.com.evil/",
        "https://router.jd.com/api",
        "https://127.0.0.1/routerjson",
    ],
)
def test_endpoint_allowlist(endpoint):
    with pytest.raises(ValidationError):
        JdConfig(endpoint=endpoint)


@pytest.mark.parametrize(
    "value",
    [
        "https://item.jd.com/123456789.html?redirect=evil",
        "https://item.jd.com/123456789.html#fragment",
        "https://item.jd.com.evil/123456789.html",
        "https://item.jd.com:443/123456789.html",
        "https://user@item.jd.com/123456789.html",
        "https://item.jd.com/0123.html",
        "https://item.jd.com/cart/123456789.html",
        "https://jingfen.jd.com/detail/opaque-id.html",
        "https://item.jd.com/123456789.html\n",
        "javascript:alert(1)",
        "https://127.0.0.1/123456789.html",
        None,
    ],
)
def test_unsafe_or_non_exact_links_rejected(value):
    assert jd_product_url(value) is None


def test_link_normalization_without_fetching_page():
    for value in (
        "item.jd.com/123.html",
        "http://item.jd.com/123.html",
        "https://item.jd.com/123.html",
    ):
        assert jd_product_url(value) == ("123", "https://item.jd.com/123.html")


@pytest.mark.parametrize(
    "rows", [[goods(materialUrl="jingfen.jd.com/detail/opaque.html")], [goods(skuId=987654321)]]
)
async def test_never_substitute_union_item_id_or_conflicting_sku(jd_config, jd_request, rows):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=envelope(rows)))
    ) as client:
        adapter = JdAdapter(jd_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(jd_request)
        assert caught.value.code == "evidence_insufficient"
        assert not adapter.allowed_ids and not adapter.search_view
        assert adapter.search_notices == [{"code": "non_exact_sku_rejected", "count": 1}]


@pytest.mark.parametrize(
    "status,document,code",
    [
        (401, {}, "authorization_denied"),
        (403, {}, "authorization_denied"),
        (429, {}, "rate_limited"),
        (503, {}, "unavailable"),
        (302, {}, "authorization_denied"),
        (200, envelope(code="410"), "authorization_denied"),
        (200, envelope(code="408"), "authorization_denied"),
        (200, envelope(code="429"), "rate_limited"),
        (200, envelope(code="401"), "invalid_arguments"),
        (200, envelope(code="500"), "unavailable"),
        (
            200,
            {"error_response": {"code": "19", "message": "do not leak provider text"}},
            "authorization_denied",
        ),
        (200, {"error_response": {"code": "51"}}, "rate_limited"),
        (200, {JD_RESPONSE: {"code": "24"}}, "authorization_denied"),
        (200, {"code": "89"}, "authorization_denied"),
        (200, [], "parse_error"),
        (200, {JD_RESPONSE: {}}, "parse_error"),
        (200, envelope(rows="invalid"), "parse_error"),
    ],
)
async def test_provider_errors_are_bounded_and_sanitized(
    jd_config, jd_request, status, document, code
):
    async with httpx.AsyncClient(
        follow_redirects=True,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                status, json=document, headers={"Location": "https://evil.invalid"}
            )
        ),
    ) as client:
        adapter = JdAdapter(jd_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(jd_request)
        assert caught.value.code == code
        assert "do not leak" not in str(caught.value)
        assert adapter.http_attempts == 1


async def test_no_matches_and_http_budget(jd_config, jd_request):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=envelope(code="201")))
    ) as client:
        adapter = JdAdapter(jd_config.model_copy(update={"max_http_requests": 1}), client)
        assert await adapter.search(jd_request) == []
        with pytest.raises(SourceError) as caught:
            await adapter.search(jd_request)
        assert caught.value.code == "budget_exhausted" and adapter.http_attempts == 1


@pytest.mark.parametrize("amount", [None, True, "NaN", "Infinity", "-1", "1.001", "1e99999"])
async def test_invalid_or_missing_price_is_not_replaced_by_discount(jd_config, jd_request, amount):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, json=envelope([goods(priceInfo={"price": amount, "lowestPrice": "10"})])
            )
        )
    ) as client:
        adapter = JdAdapter(jd_config, client)
        await adapter.search(jd_request)
        with pytest.raises(SourceError) as caught:
            await adapter.details("123456789")
        assert caught.value.code == "evidence_insufficient"


@pytest.mark.parametrize(
    "rows", [[], [goods(), goods()], [goods(materialUrl="item.jd.com/999.html")]]
)
async def test_detail_must_match_exactly_once(jd_config, jd_request, rows):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json=envelope() if len(calls) == 1 else envelope(rows))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = JdAdapter(jd_config, client)
        await adapter.search(jd_request)
        with pytest.raises(SourceError) as caught:
            await adapter.details("123456789")
        assert caught.value.code == "evidence_insufficient"


@pytest.mark.parametrize("content", [b"x" * 1_000_001, b"not-json", b"[" * 30 + b"]" * 30])
async def test_response_size_and_depth_limits(jd_config, jd_request, content):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=content))
    ) as client:
        adapter = JdAdapter(jd_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(jd_request)
        assert caught.value.code == "parse_error"


async def test_network_timeout_no_retry(jd_config, jd_request):
    def timeout(request):
        raise httpx.ReadTimeout("never expose request secret", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        adapter = JdAdapter(jd_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(jd_request)
        assert caught.value.code == "timeout"
        assert "secret" not in str(caught.value) and adapter.http_attempts == 1


async def test_invalid_market_and_keyword_rejected_locally(jd_config, jd_request, shopping_request):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("No network"))
    ) as client:
        adapter = JdAdapter(jd_config, client)
        with pytest.raises(SourceError):
            await adapter.search(shopping_request)
        for query in ("", "https://item.jd.com/123.html", "x" * 201, "bad\nquery"):
            with pytest.raises(SourceError):
                await adapter.search(jd_request, query)
        assert adapter.http_attempts == 0


async def test_documented_goodsresp_wrapper_and_decimal_json(jd_config, jd_request):
    response = json.dumps(envelope(rows={"goodsResp": goods()})).replace('"5999.90"', "5999.90")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=response))
    ) as client:
        adapter = JdAdapter(jd_config, client)
        await adapter.search(jd_request)
        assert (await adapter.details("123456789")).offer.price == Decimal("5999.90")


async def test_explicit_optional_access_token(jd_config, jd_request, monkeypatch):
    monkeypatch.setenv("JD_TEST_ACCESS_TOKEN", "offline-token")

    def respond(request):
        assert parse_qs(request.content.decode())["access_token"] == ["offline-token"]
        return httpx.Response(200, json=envelope())

    config = jd_config.model_copy(update={"access_token_env": "JD_TEST_ACCESS_TOKEN"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        assert await JdAdapter(config, client).search(jd_request) == ["123456789"]
    monkeypatch.delenv("JD_TEST_ACCESS_TOKEN")
    assert config.blockers()
