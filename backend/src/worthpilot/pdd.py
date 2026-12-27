"""Pinduoduo affiliate (DDK) adapter — experimental, CN market in CNY.

Only the official DDK gateway is used, with MD5 request signing. Prices use
``min_group_price`` (in fen) converted to yuan; coupon- or subsidy-reduced
amounts are never subtracted. Listing titles are hints only: RAM and storage
are read from explicit labels or an explicit memory+storage pair.
"""

import hashlib
import json
import re
import time
from decimal import Decimal, InvalidOperation

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from worthpilot.adapters import SourceError, check_json_depth
from worthpilot.categories import get_contract, search_term
from worthpilot.domain import Offer, ProductCandidate, ShoppingRequest, utcnow
from worthpilot.title_specs import title_specs

PDD_ENDPOINT = "https://gw-api.pinduoduo.com/api/router"
SEARCH_TYPE = "pdd.ddk.goods.search"
DETAIL_TYPE = "pdd.ddk.goods.detail"
SEARCH_RESPONSE = "goods_search_response"
DETAIL_RESPONSE = "goods_detail_response"


class PddConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    client_id: SecretStr | None = Field(default=None, repr=False, exclude=True)
    client_secret: SecretStr | None = Field(default=None, repr=False, exclude=True)
    allow_calls: bool = False
    access_approved: bool = False
    storage_approved: bool = False
    timeout_seconds: float = Field(default=15, gt=0, le=15)
    max_http_requests: int = Field(default=12, ge=1, le=12)
    max_candidates: int = Field(default=6, ge=1, le=6)
    max_response_bytes: int = Field(default=1_000_000, ge=1024, le=1_000_000)

    def credential(self, name: str) -> str:
        value = getattr(self, name)
        return value.get_secret_value() if value is not None else ""

    def blockers(self) -> list[str]:
        reasons = []
        if not self.allow_calls:
            reasons.append("Pinduoduo affiliate read-only network calls are not explicitly allowed")
        if not self.access_approved:
            reasons.append("Permission for the Pinduoduo DDK goods.search API is not confirmed")
        if not self.storage_approved:
            reasons.append(
                "Permission and retention period for storing minimal Pinduoduo affiliate facts "
                "are not confirmed"
            )
        if not self.credential("client_id") or not self.credential("client_secret"):
            reasons.append("Pinduoduo DDK client_id/client_secret are missing")
        return reasons


def pdd_signature(parameters: dict[str, str], secret: str) -> str:
    joined = "".join(key + parameters[key] for key in sorted(parameters) if key != "sign")
    return (
        hashlib.md5((secret + joined + secret).encode(), usedforsecurity=False).hexdigest().upper()
    )


def pdd_goods_sign(value: object) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= 256:
        return None
    if not all(0x21 <= ord(character) <= 0x7E for character in value):
        return None
    return value


def pdd_goods_id(value: object) -> str | None:
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        return None
    return value


def pdd_price(value: object) -> Decimal | None:
    """Convert an integer fen amount to yuan with exactly two decimals."""
    if type(value) is not int or value < 0 or value > 10**12:
        return None
    try:
        price = Decimal(value) / Decimal(100)
    except InvalidOperation:
        return None
    return price if price == price.quantize(Decimal("0.01")) else None


def _error_code(code: object, sub_code: object = None) -> str:
    value = str(code)
    sub = str(sub_code) if sub_code is not None else ""
    if value in {"40003"} or "QPS" in sub.upper():
        return "rate_limited"
    if value in {"40001", "40002"}:
        return "authorization_denied"
    if value in {"10001", "10002"}:
        return "invalid_arguments"
    return "unavailable"


class PddAdapter:
    def __init__(self, config: PddConfig, client: httpx.AsyncClient):
        self.config = config
        self.client = client
        self.allowed_ids: set[str] = set()
        self.search_view: list[dict] = []
        self.http_attempts = 0

    def capabilities(self) -> dict:
        return {
            "search": True,
            "details": True,
            "market": "PDD_CN",
            "currency": "CNY",
            "source": "pdd_ddk",
            "source_kind": "pdd_ddk",
            "protocol": "Pinduoduo DDK HTTPS / api/router",
            "methods": [SEARCH_TYPE, DETAIL_TYPE],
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

    async def _call(self, call_type: str, business: dict[str, str]) -> dict:
        if self.config.blockers():
            raise SourceError("authorization_denied", "; ".join(self.config.blockers()))
        if self.http_attempts >= self.config.max_http_requests:
            raise SourceError("budget_exhausted", "Pinduoduo HTTP request budget exhausted")
        self.http_attempts += 1
        parameters = {
            "type": call_type,
            "client_id": self.config.credential("client_id"),
            "timestamp": str(int(time.time())),
            "data_type": "JSON",
            **business,
        }
        parameters["sign"] = pdd_signature(parameters, self.config.credential("client_secret"))
        try:
            async with self.client.stream(
                "POST",
                PDD_ENDPOINT,
                data=parameters,
                headers={"Accept": "application/json", "User-Agent": "WorthPilot/0.2 (read-only)"},
                timeout=self.config.timeout_seconds,
                follow_redirects=False,
                auth=None,
            ) as response:
                if response.status_code in {401, 403}:
                    raise SourceError(
                        "authorization_denied",
                        "Pinduoduo denied access; check the DDK client credentials and permissions",
                    )
                if response.status_code == 429:
                    raise SourceError(
                        "rate_limited",
                        "Pinduoduo rate limit reached; retries stopped for this round",
                        retry_after=60,
                    )
                if 300 <= response.status_code < 400:
                    raise SourceError(
                        "authorization_denied",
                        "Pinduoduo response redirects; following redirects is refused",
                    )
                if response.status_code >= 500:
                    raise SourceError("unavailable", "The Pinduoduo affiliate API is unavailable")
                if response.status_code != 200:
                    raise SourceError("parse_error", "Pinduoduo returned an unexpected status")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > self.config.max_response_bytes:
                        raise SourceError(
                            "parse_error", "Pinduoduo response exceeds the size limit"
                        )
        except httpx.TimeoutException:
            raise SourceError(
                "timeout", "Pinduoduo read-only request timed out; no automatic retry"
            ) from None
        except httpx.HTTPError:
            raise SourceError(
                "unavailable", "Pinduoduo read-only network request failed; no automatic retry"
            ) from None
        try:
            document = json.loads(bytes(body), parse_float=Decimal)
            check_json_depth(document)
        except (ValueError, RecursionError, UnicodeError):
            raise SourceError(
                "parse_error", "Pinduoduo JSON response could not be parsed"
            ) from None
        if not isinstance(document, dict):
            raise SourceError("parse_error", "Pinduoduo response must be a JSON object")
        error = document.get("error_response")
        if isinstance(error, dict):
            raise SourceError(
                _error_code(error.get("error_code"), error.get("sub_code")),
                "Pinduoduo gateway rejected the request",
            )
        return document

    async def search(self, request: ShoppingRequest, query: str | None = None) -> list[str]:
        if request.market != "PDD_CN" or request.currency != "CNY" or request.category != "laptop":
            raise SourceError(
                "invalid_arguments",
                "The experimental Pinduoduo integration supports only PDD_CN/CNY laptop requests",
            )
        keyword = (
            query
            if query is not None
            else search_term(get_contract(request.category), request.market)
        )
        if (
            not isinstance(keyword, str)
            or not keyword.strip()
            or len(keyword) > 200
            or re.search(r"[\x00-\x1f\x7f]|://", keyword)
        ):
            raise SourceError(
                "invalid_arguments", "Pinduoduo search keyword is invalid or too long"
            )
        self.allowed_ids.clear()
        self.search_view = []
        document = await self._call(
            SEARCH_TYPE,
            {
                "keyword": keyword.strip(),
                "page": "1",
                "page_size": str(self.config.max_candidates),
            },
        )
        envelope = document.get(SEARCH_RESPONSE)
        if not isinstance(envelope, dict):
            raise SourceError("parse_error", "Pinduoduo response is missing the search envelope")
        rows = envelope.get("goods_list")
        if rows is None:
            rows = []
        if (
            not isinstance(rows, list)
            or len(rows) > 100
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise SourceError("parse_error", "Pinduoduo goods_list is not a bounded product list")
        identifiers, view = [], []
        for row in rows:
            sign = pdd_goods_sign(row.get("goods_sign"))
            if sign is None or sign in self.allowed_ids or len(identifiers) >= 6:
                continue
            if len(identifiers) >= self.config.max_candidates:
                break
            self.allowed_ids.add(sign)
            identifiers.append(sign)
            name = row.get("goods_name")
            view.append({"id": sign, "title": name[:300] if isinstance(name, str) else None})
        self.search_view = view
        if rows and not identifiers:
            raise SourceError(
                "evidence_insufficient",
                "Pinduoduo did not return a verifiable goods_sign for any candidate",
            )
        return identifiers

    def restore_search(self, identifiers: list[str], request: ShoppingRequest) -> None:
        if request.market != "PDD_CN" or any(pdd_goods_sign(item) != item for item in identifiers):
            raise SourceError("invalid_cache", "Cached product identity or market is invalid")
        self.allowed_ids.update(identifiers)

    async def details(self, item_id: str) -> ProductCandidate:
        if not isinstance(item_id, str) or item_id not in self.allowed_ids:
            raise SourceError(
                "invalid_arguments", "Pinduoduo goods_sign is not among this search's candidates"
            )
        document = await self._call(
            DETAIL_TYPE, {"goods_sign_list": json.dumps([item_id], separators=(",", ":"))}
        )
        envelope = document.get(DETAIL_RESPONSE)
        if not isinstance(envelope, dict):
            raise SourceError("parse_error", "Pinduoduo response is missing the detail envelope")
        rows = envelope.get("goods_details")
        if rows is None:
            rows = []
        if (
            not isinstance(rows, list)
            or len(rows) > 50
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise SourceError("parse_error", "Pinduoduo goods_details is not a bounded list")
        matches = [row for row in rows if row.get("goods_sign") == item_id]
        if len(matches) != 1:
            raise SourceError(
                "evidence_insufficient",
                "Pinduoduo details do not uniquely match the goods_sign from this search",
            )
        row = matches[0]
        goods_id = pdd_goods_id(row.get("goods_id"))
        if goods_id is None:
            raise SourceError("parse_error", "Pinduoduo detail is missing a verifiable goods_id")
        price = pdd_price(row.get("min_group_price"))
        if price is None:
            raise SourceError(
                "evidence_insufficient",
                "Pinduoduo has no valid listed group price; a post-coupon price is not substituted",
            )
        title = row.get("goods_name")
        title = title[:300] if isinstance(title, str) and title.strip() else None
        seller = row.get("mall_name")
        seller = seller[:200] if isinstance(seller, str) and seller.strip() else None
        facts, spec_sources, spec_excerpts = title_specs(title)
        sources = {
            "offer.source_item_id": "goods_detail_response.goods_details[].goods_sign",
            "offer.variant_id": "goods_detail_response.goods_details[].goods_sign",
            "offer.price": "goods_detail_response.goods_details[].min_group_price (fen → CNY)",
            "offer.currency": (
                "PDD_CN/CNY market contract; the API does not return a currency field"
            ),
            "offer.url": "goods_detail_response.goods_details[].goods_id (canonical product link)",
            **spec_sources,
        }
        excerpts = {
            "offer.source_item_id": f"goods_sign={item_id}",
            "offer.variant_id": f"goods_sign={item_id}",
            "offer.price": f"min_group_price={row.get('min_group_price')} (fen)",
            "offer.currency": (
                "PDD_CN/CNY market contract; the API does not return a currency field"
            ),
            "offer.url": f"goods_id={goods_id}",
            **spec_excerpts,
        }
        if seller:
            sources["offer.seller"] = "goods_detail_response.goods_details[].mall_name"
            excerpts["offer.seller"] = f"mall_name={seller}"
        try:
            return ProductCandidate(
                candidate_id="pdd:" + item_id,
                title=title,
                condition="unknown",
                offer=Offer(
                    source="pdd_ddk",
                    source_item_id=item_id,
                    variant_id=item_id,
                    market="PDD_CN",
                    currency="CNY",
                    price=price,
                    url=f"https://mobile.yangkeduo.com/goods.html?goods_id={goods_id}",
                    seller=seller,
                    observed_at=utcnow(),
                ),
                **facts,
                field_sources=sources,
                source_excerpts=excerpts,
            )
        except ValidationError:
            raise SourceError(
                "parse_error", "Pinduoduo candidate does not satisfy the current domain contract"
            ) from None
