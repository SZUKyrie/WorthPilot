import json
import re
from typing import Protocol
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from pydantic import ValidationError

from worthpilot.categories import default_query
from worthpilot.config import ROOT, Settings
from worthpilot.domain import Offer, ProductCandidate, ShoppingRequest
from worthpilot.ebay_auth import EbayAuthError, EbayTokenProvider


class SourceError(Exception):
    def __init__(self, code: str, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after

    def public(self) -> dict:
        return {"code": self.code, "message": self.message}


class CommerceAdapter(Protocol):
    async def search(self, request: ShoppingRequest, query: str | None = None) -> list[str]: ...
    async def details(self, item_id: str) -> ProductCandidate: ...
    def restore_search(self, identifiers: list[str], request: ShoppingRequest) -> None: ...
    def capabilities(self) -> dict: ...
    def health(self) -> dict: ...


class DemoAdapter:
    def __init__(self, scenario: str = "normal"):
        self.scenario = scenario
        document = json.loads((ROOT / "fixtures/catalog/laptops.json").read_text())
        if document["metadata"]["nature"] != "synthetic":
            raise ValueError("Demo catalog must declare its synthetic origin")
        self.items = {
            item["candidate_id"]: ProductCandidate.model_validate(item)
            for item in document["items"]
        }

    def capabilities(self) -> dict:
        return {
            "search": True,
            "details": True,
            "market": "EBAY_US",
            "currency": "USD",
            "source_nature": "synthetic",
            "max_candidates": 6,
        }

    def health(self) -> dict:
        return {"status": "ready", "network_probe": False, "synthetic": True}

    async def search(self, request: ShoppingRequest, query: str | None = None) -> list[str]:
        if self.scenario == "source_failure":
            raise SourceError(
                "unavailable", "Demo fault injection: product source temporarily unavailable"
            )
        if self.scenario == "empty":
            return []
        return list(self.items)[:6]

    async def details(self, item_id: str) -> ProductCandidate:
        if self.scenario == "partial" and item_id == "demo-pine-32":
            raise SourceError("unavailable", "Demo fault injection: Pine detail read failed")
        if item_id not in self.items:
            raise SourceError(
                "invalid_arguments", "Candidate is not in the catalog authorized for this read"
            )
        return self.items[item_id].model_copy(deep=True)

    def restore_search(self, identifiers: list[str], request: ShoppingRequest) -> None:
        if not set(identifiers).issubset(self.items):
            raise SourceError(
                "invalid_cache", "Cached candidate does not belong to the demo catalog"
            )


def safe_product_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in {"www.ebay.com", "ebay.com", "www.sandbox.ebay.com"}
            or parsed.username
            or parsed.password
            or parsed.port not in {None, 443}
            or not parsed.path.startswith("/itm/")
        ):
            return None
    except ValueError:
        return None
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def capacity(value: str | None) -> int | None:
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(GB|TB)\s*", value or "", re.IGNORECASE)
    if not match:
        return None
    from decimal import Decimal

    amount = Decimal(match.group(1)) * (1000 if match.group(2).upper() == "TB" else 1)
    return int(amount) if amount == int(amount) and 0 < amount <= 100000 else None


def check_json_depth(value, depth: int = 0):
    if depth > 20:
        raise SourceError("parse_error", "Source response is nested too deeply")
    if isinstance(value, dict):
        for child in value.values():
            check_json_depth(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            check_json_depth(child, depth + 1)


class EbayAdapter:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings = settings
        self.client = client
        self.base = (
            "https://api.ebay.com"
            if settings.ebay_environment == "production"
            else "https://api.sandbox.ebay.com"
        )
        self.allowed_ids: set[str] = set()
        self.static_token = settings.ebay_access_token.get_secret_value()
        self.token_provider = None
        if settings.ebay_oauth_configured():
            self.token_provider = EbayTokenProvider(
                client,
                self.base,
                settings.ebay_client_id.get_secret_value(),
                settings.ebay_client_secret.get_secret_value(),
                settings.tool_timeout_seconds,
            )

    def restore_search(self, identifiers: list[str], request: ShoppingRequest) -> None:
        if request.market != "EBAY_US" or any(
            not re.fullmatch(r"v1\|\d+\|\d+", identifier) for identifier in identifiers
        ):
            raise SourceError("invalid_cache", "Cached product identity or market is invalid")
        self.allowed_ids.update(identifiers)

    def capabilities(self) -> dict:
        return {
            "search": True,
            "details": True,
            "market": "EBAY_US",
            "currency": "USD",
            "max_candidates": 6,
            "pages": 1,
            "total_cost_guaranteed": False,
            "account_access": "not_verified",
        }

    def health(self) -> dict:
        return {
            "status": "blocked" if self.settings.blockers() else "configured_not_verified",
            "network_probe": False,
        }

    async def _bearer(self) -> str:
        if self.static_token or self.token_provider is None:
            return self.static_token
        try:
            return await self.token_provider.token()
        except EbayAuthError as error:
            raise SourceError(error.code, error.message, retry_after=error.retry_after) from error

    async def _get(self, path: str, params: dict | None = None) -> dict:
        if self.static_token or self.token_provider is None:
            return await self._request(path, params, self.static_token)
        try:
            return await self._request(path, params, await self._bearer())
        except SourceError as error:
            if error.code != "authentication_missing":
                raise
            # A minted token can be revoked or expire early; mint once more.
            self.token_provider.invalidate()
            return await self._request(path, params, await self._bearer())

    async def _request(self, path: str, params: dict | None, token: str) -> dict:
        headers = {
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
            "Accept": "application/json",
        }
        try:
            async with self.client.stream(
                "GET",
                self.base + "/buy/browse/v1/" + path,
                params=params,
                headers=headers,
                follow_redirects=False,
                timeout=self.settings.tool_timeout_seconds,
            ) as response:
                errors = {
                    400: ("invalid_arguments", "Product source rejected the query parameters"),
                    401: ("authentication_missing", "eBay credentials are invalid or expired"),
                    403: (
                        "authorization_denied",
                        "eBay denied authorization; no switch to demo data",
                    ),
                    404: ("no_match", "Product details are no longer available"),
                    429: ("rate_limited", "eBay rate limit reached; explicitly retry later"),
                }
                if response.status_code in errors:
                    retry_after = None
                    if response.status_code == 429:
                        raw = response.headers.get("Retry-After", "")
                        retry_after = float(raw) if raw.isdigit() else 60.0
                    raise SourceError(*errors[response.status_code], retry_after=retry_after)
                if response.status_code >= 500:
                    raise SourceError("unavailable", "eBay service is temporarily unavailable")
                if response.status_code != 200:
                    raise SourceError(
                        "parse_error",
                        "Product source returned an unexpected status (redirects are not followed)",
                    )
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > 1_000_000:
                        raise SourceError("parse_error", "Source response exceeds the 1 MB limit")
                document = json.loads(content)
                check_json_depth(document)
                if not isinstance(document, dict):
                    raise SourceError("parse_error", "Source response is not an object")
                return document
        except httpx.TimeoutException as error:
            raise SourceError("timeout", "eBay read timed out") from error
        except httpx.HTTPError as error:
            raise SourceError("unavailable", "eBay network read failed") from error
        except (ValueError, RecursionError) as error:
            raise SourceError("parse_error", "Source response could not be parsed") from error

    async def search(self, request: ShoppingRequest, query: str | None = None) -> list[str]:
        if self.settings.blockers():
            raise SourceError(
                "authentication_missing", "Live configuration requirements are not met"
            )
        result = await self._get(
            "item_summary/search",
            {
                "q": query or default_query(request),
                "limit": "6",
                "filter": "buyingOptions:{FIXED_PRICE}",
            },
        )
        summaries = result.get("itemSummaries", [])
        if not isinstance(summaries, list):
            raise SourceError("parse_error", "Search result structure is invalid")
        ids = []
        for item in summaries[:6]:
            item_id = item.get("itemId") if isinstance(item, dict) else None
            if (
                not isinstance(item_id, str)
                or len(item_id) > 256
                or not re.fullmatch(r"v1\|\d+\|\d+", item_id)
            ):
                raise SourceError("parse_error", "Source returned an unverifiable product identity")
            if item_id not in ids:
                ids.append(item_id)
        self.allowed_ids.update(ids)
        self.search_view = [
            {"id": item["itemId"], "title": str(item.get("title", ""))[:300]}
            for item in summaries[:6]
            if isinstance(item, dict) and item.get("itemId") in ids
        ]
        return ids

    async def details(self, item_id: str) -> ProductCandidate:
        if item_id not in self.allowed_ids:
            raise SourceError(
                "invalid_arguments", "Only candidates authorized by this search can be read"
            )
        document = await self._get("item/" + quote(item_id, safe=""))
        try:
            if document.get("itemId") != item_id:
                raise SourceError("parse_error", "Product detail identity does not match the query")
            if "FIXED_PRICE" not in document.get("buyingOptions", []):
                raise SourceError(
                    "invalid_arguments",
                    "Only fixed prices are supported; auction offers are not compared",
                )
            aspects = {
                str(aspect["name"]).casefold(): str(aspect["value"])[:200]
                for aspect in document.get("localizedAspects", [])[:100]
                if isinstance(aspect, dict) and "name" in aspect and "value" in aspect
            }
            condition = {
                "1000": "new",
                "3000": "used",
                "2000": "refurbished",
                "2500": "refurbished",
            }.get(str(document.get("conditionId")), "unknown")
            price = document["price"]
            storage = aspects.get("ssd capacity") or aspects.get("hard drive capacity")
            return ProductCandidate(
                candidate_id="ebay:" + item_id,
                title=str(document.get("title", ""))[:300] or None,
                brand=aspects.get("brand"),
                model=aspects.get("model"),
                cpu=aspects.get("processor"),
                ram_gb=capacity(aspects.get("ram size")),
                storage_gb=capacity(storage),
                condition=condition,
                offer=Offer(
                    source="ebay_browse",
                    source_item_id=item_id,
                    variant_id=item_id.split("|")[-1] if not item_id.endswith("|0") else None,
                    market="EBAY_US",
                    currency=price["currency"],
                    price=price["value"],
                    shipping=None,
                    tax=None,
                    other_fees=None,
                    url=safe_product_url(document.get("itemWebUrl")),
                ),
            )
        except (KeyError, TypeError, AttributeError, ValidationError) as error:
            raise SourceError(
                "parse_error", "Product details have missing or invalid required fields"
            ) from error
