"""eBay application access token (OAuth client_credentials).

The token is minted in memory, reused until shortly before expiry, and never
logged, persisted or returned in public payloads. Failures reuse the same typed
codes as reads so callers treat a refused token like any other blocked source.
"""

import asyncio
import base64
import json
import time
from urllib.parse import urlencode

import httpx

TOKEN_PATH = "/identity/v1/oauth2/token"
SCOPE = "https://api.ebay.com/oauth/api_scope"
REFRESH_MARGIN_SECONDS = 60.0
MAX_RESPONSE_BYTES = 16_384


class EbayAuthError(Exception):
    def __init__(self, code: str, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after


class EbayTokenProvider:
    def __init__(
        self,
        client: httpx.AsyncClient,
        base: str,
        client_id: str,
        client_secret: str,
        timeout_seconds: float,
    ):
        self.client = client
        self.url = base.rstrip("/") + TOKEN_PATH
        self.client_id = client_id
        self.client_secret = client_secret
        self.timeout_seconds = timeout_seconds
        self._lock = asyncio.Lock()
        self._token: str | None = None
        self._expires_at = 0.0

    def invalidate(self) -> None:
        self._token = None
        self._expires_at = 0.0

    async def token(self) -> str:
        async with self._lock:
            if self._token is not None and time.monotonic() < self._expires_at:
                return self._token
            return await self._mint()

    async def _mint(self) -> str:
        authorization = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode(
            "ascii"
        )
        try:
            response = await self.client.post(
                self.url,
                content=urlencode({"grant_type": "client_credentials", "scope": SCOPE}),
                headers={
                    "Authorization": f"Basic {authorization}",
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                timeout=self.timeout_seconds,
                follow_redirects=False,
            )
        except httpx.TimeoutException as error:
            raise EbayAuthError("timeout", "eBay token service timed out") from error
        except httpx.HTTPError as error:
            raise EbayAuthError("unavailable", "eBay token service is unreachable") from error
        if response.status_code == 429:
            raw = response.headers.get("Retry-After", "")
            retry_after = float(raw) if raw.isdigit() else 60.0
            raise EbayAuthError(
                "rate_limited", "eBay token service rate limit reached", retry_after
            )
        if response.status_code in {400, 401}:
            raise EbayAuthError(
                "authentication_failed", "eBay rejected the application credentials"
            )
        if response.status_code == 403:
            raise EbayAuthError(
                "authorization_denied", "eBay denied the requested application scope"
            )
        if response.status_code >= 500:
            raise EbayAuthError("unavailable", "eBay token service is temporarily unavailable")
        if response.status_code != 200:
            raise EbayAuthError("parse_error", "eBay token service returned an unexpected status")
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise EbayAuthError("parse_error", "eBay token response exceeds the size limit")
        try:
            document = json.loads(response.content)
        except ValueError as error:
            raise EbayAuthError("parse_error", "eBay token response could not be parsed") from error
        token = document.get("access_token") if isinstance(document, dict) else None
        expires_in = document.get("expires_in") if isinstance(document, dict) else None
        if not isinstance(token, str) or not token or len(token) > 4096:
            raise EbayAuthError(
                "parse_error", "eBay token response did not include an access token"
            )
        if (
            isinstance(expires_in, bool)
            or not isinstance(expires_in, (int, float))
            or expires_in <= 0
        ):
            raise EbayAuthError("parse_error", "eBay token response did not include a lifetime")
        self._token = token
        self._expires_at = time.monotonic() + max(0.0, float(expires_in) - REFRESH_MARGIN_SECONDS)
        return token
