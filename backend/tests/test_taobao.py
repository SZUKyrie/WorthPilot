import hashlib
from datetime import datetime
from decimal import Decimal
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import SecretStr

from worthpilot.adapters import SourceError
from worthpilot.taobao import (
    DETAIL_METHOD,
    DETAIL_RESPONSE,
    SEARCH_METHOD,
    SEARCH_RESPONSE,
    TAOBAO_ENDPOINT,
    TaobaoAdapter,
    TaobaoConfig,
    taobao_item_id,
    taobao_price,
    taobao_signature,
)


@pytest.fixture
def taobao_config():
    return TaobaoConfig(
        app_key=SecretStr("offline-app-key"),
        app_secret=SecretStr("offline-app-secret"),
        adzone_id=SecretStr("12345678"),
        allow_calls=True,
        access_approved=True,
        storage_approved=True,
    )


@pytest.fixture
def taobao_request(shopping_request):
    return shopping_request.model_copy(update={"market": "TAOBAO_CN", "currency": "CNY"})


def item(**changes):
    return {
        "item_id": 654321,
        "num_iid": 654321,
        "title": "测试笔记本 16G+512G 全新",
        "zk_final_price": "3299.00",
        "reserve_price": "4299.00",
        "item_url": "https://item.taobao.com/item.htm?id=654321",
        "shop_title": "离线测试店铺",
        "nick": "离线测试卖家",
        "volume": 100,
        "category_name": "笔记本电脑",
        **changes,
    }


def search_document(rows=None):
    return {
        SEARCH_RESPONSE: {
            "result_list": {"map_data": [item()] if rows is None else rows},
        }
    }


def detail_document(rows=None):
    return {DETAIL_RESPONSE: {"results": {"n_tbk_item": [item()] if rows is None else rows}}}


def test_signature_matches_documented_utf8_sorting():
    parameters = {"b": "中文", "a": "1"}
    expected = (
        hashlib.md5("secreta1b中文secret".encode(), usedforsecurity=False).hexdigest().upper()
    )
    assert taobao_signature(parameters, "secret") == expected


async def test_signed_search_and_exact_item_details(taobao_config, taobao_request):
    calls = []

    def respond(request):
        calls.append(request)
        assert request.method == "POST" and str(request.url) == TAOBAO_ENDPOINT
        assert not request.url.query and "authorization" not in request.headers
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        assert form["app_key"] == "offline-app-key"
        assert form["format"] == "json" and form["v"] == "2.0" and form["sign_method"] == "md5"
        assert form["sign"] == taobao_signature(
            {key: value for key, value in form.items() if key != "sign"}, "offline-app-secret"
        )
        timestamp = datetime.strptime(form["timestamp"], "%Y-%m-%d %H:%M:%S")
        assert (
            abs(
                (
                    datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None) - timestamp
                ).total_seconds()
            )
            < 10
        )
        if len(calls) == 1:
            assert form["method"] == SEARCH_METHOD
            assert form["q"] == "测试笔记本" and form["adzone_id"] == "12345678"
            assert form["page_no"] == "1" and form["page_size"] == "6"
            return httpx.Response(200, json=search_document())
        assert form["method"] == DETAIL_METHOD and form["num_iids"] == "654321"
        return httpx.Response(200, json=detail_document())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = TaobaoAdapter(taobao_config, client)
        assert adapter.health()["status"] == "configured_not_verified"
        assert await adapter.search(taobao_request, "测试笔记本") == ["654321"]
        candidate = await adapter.details("654321")
        assert candidate.offer.source == "taobao_tbk"
        assert candidate.offer.market == "TAOBAO_CN" and candidate.offer.currency == "CNY"
        assert candidate.offer.price == Decimal("3299.00")
        assert candidate.offer.source_item_id == candidate.offer.variant_id == "654321"
        assert candidate.offer.url == "https://item.taobao.com/item.htm?id=654321"
        assert candidate.offer.seller == "离线测试卖家"
        assert candidate.offer.available is None and candidate.offer.shipping is None
        assert candidate.condition == "unknown"
        assert candidate.ram_gb == 16 and candidate.storage_gb == 512
        assert candidate.field_sources["offer.price"].endswith("n_tbk_item[].zk_final_price")
        assert candidate.source_excerpts["offer.price"] == "zk_final_price=3299.00"
        assert adapter.search_view[0]["id"] == "654321"
        assert len(calls) == adapter.http_attempts == 2
        with pytest.raises(SourceError, match="this search's candidates"):
            await adapter.details("999999")
        assert len(calls) == 2


@pytest.mark.parametrize(
    "field",
    ["allow_calls", "access_approved", "storage_approved", "app_key", "app_secret", "adzone_id"],
)
async def test_authorization_gates_do_not_issue_network_requests(
    taobao_config, taobao_request, field
):
    value = SecretStr("") if field in {"app_key", "app_secret", "adzone_id"} else False
    config = taobao_config.model_copy(update={field: value})

    def forbidden(_):
        pytest.fail("Blocked configuration must not make HTTP requests")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        adapter = TaobaoAdapter(config, client)
        assert adapter.health()["status"] == "blocked"
        with pytest.raises(SourceError) as caught:
            await adapter.search(taobao_request)
        assert caught.value.code == "authorization_denied" and adapter.http_attempts == 0


def test_secrets_are_not_serialized(taobao_config):
    config = taobao_config.model_copy(update={"app_secret": SecretStr("explicit-taobao-secret")})
    assert config.credential("app_secret") == "explicit-taobao-secret"
    assert "explicit-taobao-secret" not in repr(config) + config.model_dump_json()
    assert "app_secret" not in config.model_dump()


@pytest.mark.parametrize(
    "status,document,code",
    [
        (401, {}, "authorization_denied"),
        (403, {}, "authorization_denied"),
        (429, {}, "rate_limited"),
        (503, {}, "unavailable"),
        (302, {}, "authorization_denied"),
        (418, {}, "parse_error"),
        (200, {"error_response": {"code": 25, "msg": "do not leak"}}, "authorization_denied"),
        (200, {"error_response": {"code": 27}}, "authorization_denied"),
        (200, {"error_response": {"code": 7}}, "rate_limited"),
        (200, {"error_response": {"code": 15, "sub_code": "isv.QPS-EXCEED"}}, "rate_limited"),
        (200, {"error_response": {"code": 42}}, "invalid_arguments"),
        (200, {"error_response": {"code": 45}}, "invalid_arguments"),
        (200, {"error_response": {"code": 15, "sub_code": "isv.UNKNOWN"}}, "unavailable"),
        (200, [], "parse_error"),
        (200, {SEARCH_RESPONSE: []}, "parse_error"),
        (200, {SEARCH_RESPONSE: {"result_list": {"map_data": "invalid"}}}, "parse_error"),
        (
            200,
            {SEARCH_RESPONSE: {"result_list": {"map_data": [{"title": "no id"}]}}},
            "evidence_insufficient",
        ),
    ],
)
async def test_provider_errors_are_bounded_and_sanitized(
    taobao_config, taobao_request, status, document, code
):
    async with httpx.AsyncClient(
        follow_redirects=True,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                status, json=document, headers={"Location": "https://evil.invalid"}
            )
        ),
    ) as client:
        adapter = TaobaoAdapter(taobao_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(taobao_request)
        assert caught.value.code == code
        assert "do not leak" not in str(caught.value)
        assert adapter.http_attempts == 1


async def test_no_matches_and_http_budget(taobao_config, taobao_request):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=search_document(rows=[])))
    ) as client:
        adapter = TaobaoAdapter(taobao_config.model_copy(update={"max_http_requests": 1}), client)
        assert await adapter.search(taobao_request) == []
        with pytest.raises(SourceError) as caught:
            await adapter.search(taobao_request)
        assert caught.value.code == "budget_exhausted" and adapter.http_attempts == 1


async def test_invalid_rows_are_skipped(taobao_config, taobao_request):
    rows = [item(item_id=None, num_iid=None), item(item_id="123")]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=search_document(rows)))
    ) as client:
        adapter = TaobaoAdapter(taobao_config, client)
        assert await adapter.search(taobao_request) == ["123"]
        assert [entry["id"] for entry in adapter.search_view] == ["123"]


@pytest.mark.parametrize(
    "amount,expected",
    [
        ("3299.00", Decimal("3299.00")),
        (Decimal("3299.00"), Decimal("3299.00")),
        (3299, Decimal("3299.00")),
        ("0", Decimal("0.00")),
    ],
)
def test_price_parsing(amount, expected):
    assert taobao_price(amount) == expected


@pytest.mark.parametrize(
    "amount", [None, True, "-1", "1.001", "NaN", "Infinity", "abc", [], 10**13]
)
async def test_invalid_or_missing_price_is_not_replaced_by_discount(
    taobao_config, taobao_request, amount
):
    calls = []

    def respond(_):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, json=search_document())
        return httpx.Response(200, json=detail_document([item(zk_final_price=amount)]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = TaobaoAdapter(taobao_config, client)
        await adapter.search(taobao_request)
        with pytest.raises(SourceError) as caught:
            await adapter.details("654321")
        assert caught.value.code == "evidence_insufficient"


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [item(), item()],
        [item(num_iid=999999, item_id=999999)],
        [item(num_iid=True, item_id=True)],
    ],
)
async def test_detail_must_match_exactly_once(taobao_config, taobao_request, rows):
    calls = []

    def respond(_):
        calls.append(1)
        return httpx.Response(
            200, json=search_document() if len(calls) == 1 else detail_document(rows)
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = TaobaoAdapter(taobao_config, client)
        await adapter.search(taobao_request)
        with pytest.raises(SourceError) as caught:
            await adapter.details("654321")
        assert caught.value.code == "evidence_insufficient"


@pytest.mark.parametrize("content", [b"x" * 1_000_001, b"not-json", b"[" * 30 + b"]" * 30])
async def test_response_size_and_depth_limits(taobao_config, taobao_request, content):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=content))
    ) as client:
        adapter = TaobaoAdapter(taobao_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(taobao_request)
        assert caught.value.code == "parse_error"


async def test_network_timeout_no_retry(taobao_config, taobao_request):
    def timeout(request):
        raise httpx.ReadTimeout("never expose request secret", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        adapter = TaobaoAdapter(taobao_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(taobao_request)
        assert caught.value.code == "timeout"
        assert "offline-app-secret" not in str(caught.value) and adapter.http_attempts == 1


async def test_invalid_market_and_keyword_rejected_locally(
    taobao_config, taobao_request, shopping_request
):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("No network"))
    ) as client:
        adapter = TaobaoAdapter(taobao_config, client)
        with pytest.raises(SourceError):
            await adapter.search(shopping_request)
        for query in ("", "https://item.taobao.com/item.htm?id=1", "x" * 201, "bad\nquery"):
            with pytest.raises(SourceError):
                await adapter.search(taobao_request, query)
        assert adapter.http_attempts == 0


def test_restore_search_validates_market_and_identity(taobao_request):
    adapter = TaobaoAdapter(TaobaoConfig(), None)
    adapter.restore_search(["654321"], taobao_request)
    assert adapter.allowed_ids == {"654321"}
    with pytest.raises(SourceError):
        adapter.restore_search(["0654321"], taobao_request)
    with pytest.raises(SourceError):
        adapter.restore_search(["654321"], taobao_request.model_copy(update={"market": "JD_CN"}))
    assert taobao_item_id(654321) == "654321" and taobao_item_id("654321") == "654321"
    assert taobao_item_id(True) is None
