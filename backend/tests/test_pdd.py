import json
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from worthpilot.adapters import SourceError
from worthpilot.pdd import (
    DETAIL_RESPONSE,
    DETAIL_TYPE,
    PDD_ENDPOINT,
    SEARCH_RESPONSE,
    SEARCH_TYPE,
    PddAdapter,
    PddConfig,
    pdd_goods_sign,
    pdd_price,
    pdd_signature,
)


@pytest.fixture
def pdd_config():
    return PddConfig(
        client_id=SecretStr("offline-client-id"),
        client_secret=SecretStr("offline-client-secret"),
        allow_calls=True,
        access_approved=True,
        storage_approved=True,
    )


@pytest.fixture
def pdd_request(shopping_request):
    return shopping_request.model_copy(update={"market": "PDD_CN", "currency": "CNY"})


def goods(**changes):
    return {
        "goods_id": 123456789,
        "goods_name": "测试笔记本 16GB内存 512GB固态 全新",
        "goods_sign": "E*offline-sign-1",
        "goods_desc": "离线构造测试商品",
        "min_group_price": 299900,
        "min_normal_price": 359900,
        "mall_name": "离线测试店铺",
        "sold_quantity": 100,
        **changes,
    }


def search_document(rows=None):
    return {SEARCH_RESPONSE: {"goods_list": [goods()] if rows is None else rows}}


def detail_document(rows=None):
    return {DETAIL_RESPONSE: {"goods_details": [goods()] if rows is None else rows}}


def test_signature_matches_documented_utf8_sorting():
    parameters = {"b": "中文", "a": "1", "sign": "old"}
    import hashlib

    expected = (
        hashlib.md5("secreta1b中文secret".encode(), usedforsecurity=False).hexdigest().upper()
    )
    assert pdd_signature(parameters, "secret") == expected


async def test_signed_search_and_exact_sign_details(pdd_config, pdd_request):
    calls = []

    def respond(request):
        calls.append(request)
        assert request.method == "POST" and str(request.url) == PDD_ENDPOINT
        assert not request.url.query and "authorization" not in request.headers
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        assert form["client_id"] == "offline-client-id" and form["data_type"] == "JSON"
        assert form["timestamp"].isdigit()
        assert form["sign"] == pdd_signature(form, "offline-client-secret")
        if len(calls) == 1:
            assert form["type"] == SEARCH_TYPE
            assert form["keyword"] == "测试笔记本"
            assert form["page"] == "1" and form["page_size"] == "6"
            return httpx.Response(200, json=search_document())
        assert form["type"] == DETAIL_TYPE
        assert json.loads(form["goods_sign_list"]) == ["E*offline-sign-1"]
        return httpx.Response(200, json=detail_document())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = PddAdapter(pdd_config, client)
        assert adapter.health()["status"] == "configured_not_verified"
        assert await adapter.search(pdd_request, "测试笔记本") == ["E*offline-sign-1"]
        candidate = await adapter.details("E*offline-sign-1")
        assert candidate.offer.source == "pdd_ddk"
        assert candidate.offer.market == "PDD_CN" and candidate.offer.currency == "CNY"
        assert candidate.offer.price == Decimal("2999.00")
        assert candidate.offer.source_item_id == candidate.offer.variant_id == "E*offline-sign-1"
        assert candidate.offer.url == "https://mobile.yangkeduo.com/goods.html?goods_id=123456789"
        assert candidate.offer.seller == "离线测试店铺"
        assert candidate.offer.available is None and candidate.offer.shipping is None
        assert candidate.condition == "unknown"
        assert candidate.ram_gb == 16 and candidate.storage_gb == 512
        assert candidate.field_sources["offer.price"].startswith(
            "goods_detail_response.goods_details[].min_group_price"
        )
        assert candidate.source_excerpts["offer.price"] == "min_group_price=299900 (fen)"
        assert adapter.search_view[0] == {
            "id": "E*offline-sign-1",
            "title": "测试笔记本 16GB内存 512GB固态 全新",
        }
        assert len(calls) == adapter.http_attempts == 2
        with pytest.raises(SourceError, match="this search's candidates"):
            await adapter.details("E*other")
        assert len(calls) == 2


@pytest.mark.parametrize(
    "field", ["allow_calls", "access_approved", "storage_approved", "client_id", "client_secret"]
)
async def test_authorization_gates_do_not_issue_network_requests(pdd_config, pdd_request, field):
    value = SecretStr("") if field.startswith("client_") else False
    config = pdd_config.model_copy(update={field: value})

    def forbidden(_):
        pytest.fail("Blocked configuration must not make HTTP requests")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        adapter = PddAdapter(config, client)
        assert adapter.health()["status"] == "blocked"
        with pytest.raises(SourceError) as caught:
            await adapter.search(pdd_request)
        assert caught.value.code == "authorization_denied" and adapter.http_attempts == 0


def test_secrets_are_not_serialized(pdd_config):
    config = pdd_config.model_copy(update={"client_secret": SecretStr("explicit-pdd-secret")})
    assert config.credential("client_secret") == "explicit-pdd-secret"
    assert "explicit-pdd-secret" not in repr(config) + config.model_dump_json()
    assert "client_secret" not in config.model_dump()


@pytest.mark.parametrize(
    "status,document,code",
    [
        (401, {}, "authorization_denied"),
        (403, {}, "authorization_denied"),
        (429, {}, "rate_limited"),
        (503, {}, "unavailable"),
        (302, {}, "authorization_denied"),
        (418, {}, "parse_error"),
        (500, {}, "unavailable"),
        (
            200,
            {"error_response": {"error_code": 40001, "error_msg": "do not leak"}},
            "authorization_denied",
        ),
        (200, {"error_response": {"error_code": 40002}}, "authorization_denied"),
        (200, {"error_response": {"error_code": 40003}}, "rate_limited"),
        (
            200,
            {"error_response": {"error_code": 50000, "sub_code": "isv.QPS-EXCEED"}},
            "rate_limited",
        ),
        (200, {"error_response": {"error_code": 10001}}, "invalid_arguments"),
        (200, {"error_response": {"error_code": 10002}}, "invalid_arguments"),
        (200, {"error_response": {"error_code": 50000, "sub_code": "isv.UNKNOWN"}}, "unavailable"),
        (200, [], "parse_error"),
        (200, {SEARCH_RESPONSE: []}, "parse_error"),
        (200, {SEARCH_RESPONSE: {"goods_list": "invalid"}}, "parse_error"),
        (
            200,
            {SEARCH_RESPONSE: {"goods_list": [{"goods_name": "no sign"}]}},
            "evidence_insufficient",
        ),
    ],
)
async def test_provider_errors_are_bounded_and_sanitized(
    pdd_config, pdd_request, status, document, code
):
    async with httpx.AsyncClient(
        follow_redirects=True,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                status, json=document, headers={"Location": "https://evil.invalid"}
            )
        ),
    ) as client:
        adapter = PddAdapter(pdd_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(pdd_request)
        assert caught.value.code == code
        assert "do not leak" not in str(caught.value)
        assert adapter.http_attempts == 1


async def test_no_matches_and_http_budget(pdd_config, pdd_request):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=search_document(rows=[])))
    ) as client:
        adapter = PddAdapter(pdd_config.model_copy(update={"max_http_requests": 1}), client)
        assert await adapter.search(pdd_request) == []
        with pytest.raises(SourceError) as caught:
            await adapter.search(pdd_request)
        assert caught.value.code == "budget_exhausted" and adapter.http_attempts == 1


async def test_invalid_rows_are_skipped_but_reported(pdd_config, pdd_request):
    rows = [goods(goods_sign=None), goods(goods_sign="E*kept")]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=search_document(rows)))
    ) as client:
        adapter = PddAdapter(pdd_config, client)
        assert await adapter.search(pdd_request) == ["E*kept"]
        assert [entry["id"] for entry in adapter.search_view] == ["E*kept"]


@pytest.mark.parametrize("value", [None, "", "has space", "line\nbreak", "x" * 257, 123])
def test_goods_sign_validation(value):
    assert pdd_goods_sign(value) is None


def test_goods_sign_accepts_documented_opaque_ascii():
    assert pdd_goods_sign("E*abc123+/=") == "E*abc123+/="


@pytest.mark.parametrize(
    "amount,expected",
    [(299900, Decimal("2999.00")), (0, Decimal("0.00")), (1, Decimal("0.01"))],
)
def test_fen_to_yuan_conversion(amount, expected):
    assert pdd_price(amount) == expected


@pytest.mark.parametrize("amount", [None, True, -1, 1.5, "299900", 10**13])
async def test_invalid_or_missing_price_is_not_replaced_by_discount(
    pdd_config, pdd_request, amount
):
    calls = []

    def respond(_):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, json=search_document())
        return httpx.Response(200, json=detail_document([goods(min_group_price=amount)]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = PddAdapter(pdd_config, client)
        await adapter.search(pdd_request)
        with pytest.raises(SourceError) as caught:
            await adapter.details("E*offline-sign-1")
        assert caught.value.code == "evidence_insufficient"


@pytest.mark.parametrize(
    "rows", [[], [goods(), goods()], [goods(goods_sign="E*other")], [goods(goods_id=0)]]
)
async def test_detail_must_match_exactly_once(pdd_config, pdd_request, rows):
    calls = []

    def respond(_):
        calls.append(1)
        return httpx.Response(
            200, json=search_document() if len(calls) == 1 else detail_document(rows)
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = PddAdapter(pdd_config, client)
        await adapter.search(pdd_request)
        with pytest.raises(SourceError) as caught:
            await adapter.details("E*offline-sign-1")
        assert caught.value.code in {"evidence_insufficient", "parse_error"}


@pytest.mark.parametrize("content", [b"x" * 1_000_001, b"not-json", b"[" * 30 + b"]" * 30])
async def test_response_size_and_depth_limits(pdd_config, pdd_request, content):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=content))
    ) as client:
        adapter = PddAdapter(pdd_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(pdd_request)
        assert caught.value.code == "parse_error"


async def test_network_timeout_no_retry(pdd_config, pdd_request):
    def timeout(request):
        raise httpx.ReadTimeout("never expose request secret", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        adapter = PddAdapter(pdd_config, client)
        with pytest.raises(SourceError) as caught:
            await adapter.search(pdd_request)
        assert caught.value.code == "timeout"
        assert "offline-client-secret" not in str(caught.value) and adapter.http_attempts == 1


async def test_invalid_market_and_keyword_rejected_locally(
    pdd_config, pdd_request, shopping_request
):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("No network"))
    ) as client:
        adapter = PddAdapter(pdd_config, client)
        with pytest.raises(SourceError):
            await adapter.search(shopping_request)
        for query in ("", "https://abc.com", "x" * 201, "bad\nquery"):
            with pytest.raises(SourceError):
                await adapter.search(pdd_request, query)
        assert adapter.http_attempts == 0


def test_restore_search_validates_market_and_identity(pdd_request):
    adapter = PddAdapter(PddConfig(), None)
    adapter.restore_search(["E*sign-1"], pdd_request)
    assert adapter.allowed_ids == {"E*sign-1"}
    with pytest.raises(SourceError):
        adapter.restore_search(["bad sign"], pdd_request)
    with pytest.raises(SourceError):
        adapter.restore_search(["E*sign-1"], pdd_request.model_copy(update={"market": "JD_CN"}))
