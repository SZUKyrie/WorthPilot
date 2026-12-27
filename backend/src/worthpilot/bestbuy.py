"""Best Buy Products API adapter (official developer key, read-only).

Only the US market in USD is supported. Prices are Best Buy's `salePrice`;
specifications come from the structured `details` name/value pairs, with the
product name used only as a fallback when a detail is absent. Responses are
not cached beyond the run's minimal evidence, matching the API terms.
"""

import json
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, quote, urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from worthpilot.adapters import SourceError, capacity, check_json_depth
from worthpilot.categories import get_contract, search_term
from worthpilot.domain import Offer, ProductCandidate, ShoppingRequest, utcnow

BESTBUY_ENDPOINT = "https://api.bestbuy.com/v1/products"
SEARCH_SHOW = "sku,name"
DETAIL_SHOW = (
    "sku,name,salePrice,url,condition,manufacturer,modelNumber,"
    "onlineAvailability,priceRestriction,details"
)
RAM_DETAIL_NAMES = frozenset({"ram", "memory", "memory ram", "installed ram", "standard memory"})
STORAGE_DETAIL_NAMES = frozenset(
    {
        "total storage capacity",
        "solid state drive capacity",
        "hard drive capacity",
        "storage capacity",
        "storage",
    }
)


class BestBuyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    api_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    allow_calls: bool = False
    access_approved: bool = False
    storage_approved: bool = False
    timeout_seconds: float = Field(default=15, gt=0, le=15)
    max_http_requests: int = Field(default=12, ge=1, le=12)
    max_candidates: int = Field(default=6, ge=1, le=6)
    max_response_bytes: int = Field(default=1_000_000, ge=1024, le=1_000_000)

    def blockers(self) -> list[str]:
        reasons = []
        if not self.api_key or not self.api_key.get_secret_value():
            reasons.append("Best Buy API key is missing")
        if not self.access_approved:
            reasons.append("Permission for the Best Buy Products API is not confirmed")
        if not self.storage_approved:
            reasons.append(
                "Permission and short retention for storing minimal Best Buy facts "
                "are not confirmed"
            )
        if not self.allow_calls:
            reasons.append("Best Buy read-only network calls are not explicitly allowed")
        return reasons


def bestbuy_sku(value: object) -> str | None:
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        return None
    return value


def bestbuy_product_url(value: object, sku: str) -> str | None:
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\s\\]", value):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"www.bestbuy.com", "bestbuy.com"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in {None, 443}
        or parsed.fragment
        or not re.fullmatch(r"/site/[A-Za-z0-9._%/-]{1,300}\.p", parsed.path)
    ):
        return None
    query = parse_qsl(parsed.query)
    if query and query != [("skuId", sku)]:
        return None
    return urlunsplit(
        ("https", "www.bestbuy.com", parsed.path, f"skuId={sku}" if query else "", "")
    )


def detail_capacity(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    normalized = re.sub(r"\bgigabytes?\b", "GB", value, flags=re.IGNORECASE)
    normalized = re.sub(r"\bterabytes?\b", "TB", normalized, flags=re.IGNORECASE)
    return capacity(normalized)


def condition_name(value: object) -> str:
    text = value.strip().casefold() if isinstance(value, str) else ""
    if text == "new":
        return "new"
    if "refurb" in text:
        return "refurbished"
    if text in {"open box", "open-box", "pre-owned", "used"}:
        return "used"
    return "unknown"


def product_specs(document: dict) -> tuple[dict, dict, dict]:
    """Read RAM/storage from Best Buy's structured details; title text is fallback only."""
    values: dict[str, set[int]] = {"ram_gb": set(), "storage_gb": set()}
    evidence: dict[str, dict[int, tuple[str, str]]] = {"ram_gb": {}, "storage_gb": {}}
    details = document.get("details")
    if details is not None and not isinstance(details, list):
        raise SourceError("parse_error", "Best Buy details list is invalid")
    for pair in (details or [])[:100]:
        if not isinstance(pair, dict):
            continue
        name, value = pair.get("name"), pair.get("value")
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        key = " ".join(name.casefold().replace("(", " ").replace(")", " ").split())
        parsed = detail_capacity(value)
        if parsed is None:
            continue
        if key in RAM_DETAIL_NAMES:
            field = "ram_gb"
        elif key in STORAGE_DETAIL_NAMES:
            field = "storage_gb"
        else:
            continue
        values[field].add(parsed)
        evidence[field].setdefault(parsed, (f"details.{name}", f"details[{name}]: {value}"[:200]))
    title = document.get("name")
    patterns = {
        "ram_gb": r"\b(\d+(?:\.\d+)?\s*(?:GB|TB))\s+Memory\b",
        "storage_gb": r"\b(\d+(?:\.\d+)?\s*(?:GB|TB))\s+(?:SSD|Solid State Drive|Flash Storage)\b",
    }
    for field, pattern in patterns.items():
        if values[field] or not isinstance(title, str):
            continue
        for match in re.finditer(pattern, title, re.IGNORECASE):
            parsed = capacity(match.group(1))
            if parsed is not None:
                values[field].add(parsed)
                evidence[field].setdefault(parsed, ("name", "name: " + match.group(0)[:150]))
    facts: dict[str, int | None] = {}
    sources: dict[str, str] = {}
    excerpts: dict[str, str] = {}
    for field, numbers in values.items():
        if len(numbers) == 1:
            value = next(iter(numbers))
            facts[field] = value
            sources[field], excerpts[field] = evidence[field][value]
        else:
            facts[field] = None
    return facts, sources, excerpts


class BestBuyAdapter:
    def __init__(self, config: BestBuyConfig, client: httpx.AsyncClient):
        self.config = config
        self.client = client
        self.allowed_ids: set[str] = set()
        self.search_view: list[dict] = []
        self.http_attempts = 0

    def capabilities(self) -> dict:
        return {
            "search": True,
            "details": True,
            "market": "BESTBUY_US",
            "currency": "USD",
            "source": "bestbuy_products",
            "protocol": "Best Buy Products API (developer key)",
            "max_candidates": self.config.max_candidates,
            "pages": 1,
            "max_http_requests": self.config.max_http_requests,
            "exact_specs": False,
            "total_cost_guaranteed": False,
            "account_access": "not_verified",
        }

    def health(self) -> dict:
        reasons = self.config.blockers()
        return {
            "status": "blocked" if reasons else "configured_not_verified",
            "network_probe": False,
            "blockers": reasons,
        }

    async def _get(self, path: str, params: dict[str, str]) -> dict:
        if self.config.blockers():
            raise SourceError("authorization_denied", "; ".join(self.config.blockers()))
        if self.http_attempts >= self.config.max_http_requests:
            raise SourceError("budget_exhausted", "Best Buy HTTP request budget exhausted")
        self.http_attempts += 1
        query = {"format": "json", **params, "apiKey": self.config.api_key.get_secret_value()}
        try:
            async with self.client.stream(
                "GET",
                BESTBUY_ENDPOINT + path,
                params=query,
                headers={"Accept": "application/json", "User-Agent": "WorthPilot/0.2 (read-only)"},
                timeout=self.config.timeout_seconds,
                follow_redirects=False,
                auth=None,
            ) as response:
                if response.status_code == 400:
                    raise SourceError("invalid_arguments", "Best Buy rejected the query parameters")
                if response.status_code in {401, 403}:
                    raise SourceError(
                        "authorization_denied",
                        "Best Buy denied access; check the API key and its permissions",
                    )
                if response.status_code == 404:
                    raise SourceError("no_match", "This Best Buy product is no longer available")
                if response.status_code == 429:
                    raise SourceError(
                        "rate_limited",
                        "Best Buy rate limit reached; retries stopped for this round",
                        retry_after=60,
                    )
                if 300 <= response.status_code < 400:
                    raise SourceError(
                        "authorization_denied",
                        "Best Buy response redirects; following redirects is refused",
                    )
                if response.status_code >= 500:
                    raise SourceError("unavailable", "Best Buy is temporarily unavailable")
                if response.status_code != 200:
                    raise SourceError("parse_error", "Best Buy returned an unexpected status")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > self.config.max_response_bytes:
                        raise SourceError("parse_error", "Best Buy response exceeds the size limit")
        except httpx.TimeoutException:
            raise SourceError("timeout", "Best Buy read-only request timed out") from None
        except httpx.HTTPError:
            raise SourceError("unavailable", "Best Buy read-only network request failed") from None
        try:
            document = json.loads(bytes(body), parse_float=Decimal)
            check_json_depth(document)
        except (ValueError, RecursionError, UnicodeError):
            raise SourceError("parse_error", "Best Buy JSON response could not be parsed") from None
        if not isinstance(document, dict):
            raise SourceError("parse_error", "Best Buy response must be a JSON object")
        return document

    @staticmethod
    def _tokens(keyword: str) -> list[str]:
        if not isinstance(keyword, str) or len(keyword) > 200:
            return []
        tokens = keyword.split()
        if len(tokens) > 6 or any(
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,59}", token) for token in tokens
        ):
            return []
        return tokens

    async def search(self, request: ShoppingRequest, query: str | None = None) -> list[str]:
        if (
            request.market != "BESTBUY_US"
            or request.currency != "USD"
            or request.category != "laptop"
        ):
            raise SourceError(
                "invalid_arguments", "Best Buy supports only BESTBUY_US/USD laptop requests"
            )
        keyword = (
            query
            if query is not None
            else search_term(get_contract(request.category), request.market)
        )
        if isinstance(keyword, str) and re.search(r"[\x00-\x1f\x7f]|://", keyword):
            raise SourceError("invalid_arguments", "Best Buy search keyword is invalid or too long")
        tokens = self._tokens(keyword)
        if not tokens:
            raise SourceError("invalid_arguments", "Best Buy search keyword is invalid or too long")
        parts = [f"search={quote(token, safe='')}" for token in tokens]
        if request.budget is not None and request.budget_basis == "item":
            parts.append(f"salePrice<={request.budget}")
        self.allowed_ids.clear()
        self.search_view = []
        document = await self._get(
            "(" + "&".join(parts) + ")",
            {"show": SEARCH_SHOW, "pageSize": str(self.config.max_candidates), "page": "1"},
        )
        products = document.get("products")
        if (
            not isinstance(products, list)
            or len(products) > 100
            or any(not isinstance(product, dict) for product in products)
        ):
            raise SourceError("parse_error", "Best Buy response is missing a bounded product list")
        identifiers, view = [], []
        for product in products[: self.config.max_candidates]:
            sku = bestbuy_sku(product.get("sku"))
            if sku is None:
                raise SourceError("parse_error", "Best Buy returned an unverifiable SKU")
            if sku in identifiers:
                continue
            identifiers.append(sku)
            name = product.get("name")
            view.append({"id": sku, "title": name[:300] if isinstance(name, str) else None})
        self.allowed_ids.update(identifiers)
        self.search_view = view
        return identifiers

    def restore_search(self, identifiers: list[str], request: ShoppingRequest) -> None:
        if request.market != "BESTBUY_US" or any(bestbuy_sku(item) != item for item in identifiers):
            raise SourceError("invalid_cache", "Cached product identity or market is invalid")
        self.allowed_ids.update(identifiers)

    async def details(self, item_id: str) -> ProductCandidate:
        if not isinstance(item_id, str) or item_id not in self.allowed_ids:
            raise SourceError(
                "invalid_arguments", "Best Buy SKU is not among this search's candidates"
            )
        document = await self._get("/" + item_id + ".json", {"show": DETAIL_SHOW})
        if bestbuy_sku(document.get("sku")) != item_id:
            raise SourceError("parse_error", "Best Buy detail identity does not match the query")
        restriction = document.get("priceRestriction")
        if restriction not in (None, ""):
            raise SourceError(
                "evidence_insufficient",
                "Best Buy restricts the displayed price (MAP/ICR); "
                "the listed price cannot be verified",
            )
        amount = document.get("salePrice")
        try:
            if isinstance(amount, bool) or not isinstance(amount, (int, Decimal)):
                raise ValueError
            price = Decimal(amount)
            if (
                not price.is_finite()
                or price < 0
                or price > Decimal("9999999999.99")
                or price != price.quantize(Decimal("0.01"))
            ):
                raise ValueError
        except (InvalidOperation, ValueError):
            raise SourceError(
                "evidence_insufficient", "Best Buy has no valid listed sale price"
            ) from None
        facts, spec_sources, excerpts = product_specs(document)
        name = document.get("name")
        brand = document.get("manufacturer")
        brand = brand.strip()[:200] if isinstance(brand, str) and brand.strip() else None
        model = document.get("modelNumber")
        model = model.strip()[:100] if isinstance(model, str) and model.strip() else None
        available = document.get("onlineAvailability")
        title = name[:300] if isinstance(name, str) and name.strip() else None
        sources = {
            "offer.source_item_id": "sku",
            "offer.variant_id": "sku",
            "offer.price": "salePrice",
            "offer.currency": (
                "BESTBUY_US/USD market contract; the API does not return a currency field"
            ),
            "offer.url": "url",
            **spec_sources,
        }
        excerpts = {
            "offer.source_item_id": f"sku={item_id}",
            "offer.variant_id": f"sku={item_id}",
            "offer.price": f"salePrice={price}",
            "offer.currency": (
                "BESTBUY_US/USD market contract; the API does not return a currency field"
            ),
            "offer.url": f"url={document.get('url')}",
            **excerpts,
        }
        if brand:
            sources["brand"] = "manufacturer"
            excerpts["brand"] = f"manufacturer={brand}"
        if model:
            sources["model"] = "modelNumber"
            excerpts["model"] = f"modelNumber={model}"
        if isinstance(name, str) and name.strip():
            sources["title"] = "name"
            excerpts["title"] = f"name={title}"
        try:
            return ProductCandidate(
                candidate_id="bestbuy:" + item_id,
                title=title,
                brand=brand,
                model=model,
                **facts,
                condition=condition_name(document.get("condition")),
                offer=Offer(
                    source="bestbuy_products",
                    source_item_id=item_id,
                    variant_id=item_id,
                    market="BESTBUY_US",
                    currency="USD",
                    price=price,
                    url=bestbuy_product_url(document.get("url"), item_id),
                    available=available if type(available) is bool else None,
                    observed_at=utcnow(),
                ),
                field_sources=sources,
                source_excerpts=excerpts,
            )
        except ValidationError:
            raise SourceError(
                "parse_error", "Best Buy candidate does not satisfy the current domain contract"
            ) from None
