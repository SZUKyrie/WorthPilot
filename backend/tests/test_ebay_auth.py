import asyncio
import base64
import json

import httpx
import pytest
from pydantic import SecretStr

from worthpilot.adapters import EbayAdapter, SourceError
from worthpilot.ebay_auth import EbayTokenProvider


def oauth_configuration(settings):
    return settings.model_copy(
        update={
            "data_mode": "live",
            "allow_ebay_calls": True,
            "ebay_access_approved": True,
            "ebay_storage_approved": True,
            "ebay_access_token": SecretStr(""),
            "ebay_client_id": SecretStr("test-client-id"),
            "ebay_client_secret": SecretStr("test-client-secret"),
        }
    )


def token_success(token="minted-token-1", expires_in=7200):
    return httpx.Response(200, json={"access_token": token, "expires_in": expires_in})


async def test_minted_token_is_used_for_reads_and_cached(settings, shopping_request):
    calls = {"token": 0, "browse": 0}

    def respond(request):
        if request.url.path == "/identity/v1/oauth2/token":
            calls["token"] += 1
            assert request.method == "POST"
            expected = base64.b64encode(b"test-client-id:test-client-secret").decode()
            assert request.headers["Authorization"] == f"Basic {expected}"
            assert request.headers["Content-Type"].startswith("application/x-www-form-urlencoded")
            body = request.content.decode()
            assert "grant_type=client_credentials" in body
            assert "scope=https%3A%2F%2Fapi.ebay.com%2Foauth%2Fapi_scope" in body
            return token_success()
        calls["browse"] += 1
        assert request.headers["Authorization"] == "Bearer minted-token-1"
        return httpx.Response(200, json={"itemSummaries": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = EbayAdapter(oauth_configuration(settings), client)
        assert adapter.health()["status"] == "configured_not_verified"
        assert await adapter.search(shopping_request) == []
        assert await adapter.search(shopping_request) == []
    assert calls == {"token": 1, "browse": 2}


async def test_browse_401_invalidates_and_mints_once_more(settings, shopping_request):
    tokens = ["stale-token", "fresh-token"]
    seen = []

    def respond(request):
        if request.url.path == "/identity/v1/oauth2/token":
            return token_success(tokens.pop(0))
        seen.append(request.headers["Authorization"])
        if request.headers["Authorization"] == "Bearer stale-token":
            return httpx.Response(401, json={"errors": []})
        return httpx.Response(200, json={"itemSummaries": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = EbayAdapter(oauth_configuration(settings), client)
        assert await adapter.search(shopping_request) == []
        assert seen == ["Bearer stale-token", "Bearer fresh-token"]
        assert await adapter.search(shopping_request) == []
        assert seen == ["Bearer stale-token", "Bearer fresh-token", "Bearer fresh-token"]


async def test_rejected_fresh_token_is_not_retried_forever(settings, shopping_request):
    mints = []

    def respond(request):
        if request.url.path == "/identity/v1/oauth2/token":
            mints.append(1)
            return token_success(f"token-{len(mints)}")
        return httpx.Response(401)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = EbayAdapter(oauth_configuration(settings), client)
        with pytest.raises(SourceError) as error:
            await adapter.search(shopping_request)
    assert error.value.code == "authentication_missing"
    assert len(mints) == 2


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "authentication_failed"),
        (401, "authentication_failed"),
        (403, "authorization_denied"),
        (429, "rate_limited"),
        (503, "unavailable"),
        (302, "parse_error"),
    ],
)
async def test_token_endpoint_errors_are_typed(settings, shopping_request, status, code):
    def respond(request):
        if request.url.path == "/identity/v1/oauth2/token":
            headers = {"Retry-After": "12"} if status == 429 else {}
            return httpx.Response(status, headers=headers, json={"error": "denied"})
        raise AssertionError("Browse must not be called without a token")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = EbayAdapter(oauth_configuration(settings), client)
        with pytest.raises(SourceError) as error:
            await adapter.search(shopping_request)
    assert error.value.code == code
    if status == 429:
        assert error.value.retry_after == 12.0


@pytest.mark.parametrize(
    "body", [b"not json", json.dumps({"expires_in": 7200}).encode(), b"[]", b"x" * 20000]
)
async def test_malformed_token_responses_are_parse_errors(settings, shopping_request, body):
    def respond(request):
        if request.url.path == "/identity/v1/oauth2/token":
            return httpx.Response(200, content=body)
        raise AssertionError("Browse must not be called without a token")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = EbayAdapter(oauth_configuration(settings), client)
        with pytest.raises(SourceError) as error:
            await adapter.search(shopping_request)
    assert error.value.code == "parse_error"


async def test_token_endpoint_timeout_and_network_failure_are_retryable(settings, shopping_request):
    class TimeoutTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            raise httpx.ReadTimeout("slow", request=request)

    class OfflineTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            raise httpx.ConnectError("offline", request=request)

    configuration = oauth_configuration(settings)
    for transport, code in ((TimeoutTransport(), "timeout"), (OfflineTransport(), "unavailable")):
        async with httpx.AsyncClient(transport=transport) as client:
            adapter = EbayAdapter(configuration, client)
            with pytest.raises(SourceError) as error:
                await adapter.search(shopping_request)
        assert error.value.code == code


async def test_concurrent_reads_share_one_mint(settings, shopping_request):
    mints = []

    async def handle(request: httpx.Request):
        if request.url.path == "/identity/v1/oauth2/token":
            mints.append(1)
            await asyncio.sleep(0.01)
            return token_success()
        return httpx.Response(200, json={"itemSummaries": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = EbayAdapter(oauth_configuration(settings), client)
        await asyncio.gather(*(adapter.search(shopping_request) for _ in range(5)))
    assert len(mints) == 1


async def test_provider_remints_after_expiry_invalidation(settings):
    mints = []

    def respond(request):
        mints.append(1)
        return token_success(f"token-{len(mints)}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = EbayTokenProvider(client, "https://api.ebay.com", "id", "secret", 5)
        assert await provider.token() == "token-1"
        await provider.token()
        assert len(mints) == 1
        provider.invalidate()
        assert await provider.token() == "token-2"
        provider._expires_at = 0.0
        assert await provider.token() == "token-3"
    assert len(mints) == 3


async def test_static_token_still_wins_when_both_are_configured(settings, shopping_request):
    def respond(request):
        assert request.url.path != "/identity/v1/oauth2/token"
        assert request.headers["Authorization"] == "Bearer static-token"
        return httpx.Response(200, json={"itemSummaries": []})

    configuration = oauth_configuration(settings).model_copy(
        update={"ebay_access_token": SecretStr("static-token")}
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = EbayAdapter(configuration, client)
        assert await adapter.search(shopping_request) == []


def test_blockers_accept_client_credentials_instead_of_static_token(settings):
    configuration = oauth_configuration(settings)
    assert configuration.data_blockers() == []
    assert configuration.ebay_oauth_configured() is True
    missing = configuration.model_copy(
        update={"ebay_client_secret": SecretStr(""), "ebay_client_id": SecretStr("")}
    )
    assert any("EBAY_ACCESS_TOKEN" in reason for reason in missing.data_blockers())
    assert missing.ebay_oauth_configured() is False
    only_id = configuration.model_copy(update={"ebay_client_secret": SecretStr("")})
    assert only_id.data_blockers()
