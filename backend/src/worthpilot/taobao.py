"""Taobao Union (TBK) adapter — experimental, CN market in CNY.

Uses the official Taobao Open Platform gateway with MD5 signing. Prices use
``zk_final_price``; coupon amounts are never subtracted. The affiliate
``adzone_id`` is required for search. Listing titles are hints only: RAM and
storage are read from explicit labels or an explicit memory+storage pair.
"""

import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from worthpilot.adapters import SourceError, check_json_depth
from worthpilot.categories import get_contract, search_term
from worthpilot.domain import Offer, ProductCandidate, ShoppingRequest, utcnow
from worthpilot.title_specs import title_specs

TAOBAO_ENDPOINT = "https://eco.taobao.com/router/rest"
SEARCH_METHOD = "taobao.tbk.dg.material.optional"
DETAIL_METHOD = "taobao.tbk.item.info.get"
SEARCH_RESPONSE = "tbk_dg_material_optional_response"
DETAIL_RESPONSE = "tbk_item_info_get_response"


class TaobaoConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    app_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    app_secret: SecretStr | None = Field(default=None, repr=False, exclude=True)
    adzone_id: SecretStr | None = Field(default=None, repr=False, exclude=True)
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
            reasons.append("Taobao Union read-only network calls are not explicitly allowed")
        if not self.access_approved:
            reasons.append("Permission for the Taobao Union material.optional API is not confirmed")
        if not self.storage_approved:
            reasons.append(
                "Permission and retention period for storing minimal Taobao Union facts "
                "are not confirmed"
            )
        if not self.credential("app_key") or not self.credential("app_secret"):
            reasons.append("Taobao Union app_key/app_secret are missing")
        if not self.credential("adzone_id"):
            reasons.append("Taobao Union adzone_id for affiliate search is missing")
        return reasons


def taobao_signature(parameters: dict[str, str], secret: str) -> str:
    joined = "".join(key + parameters[key] for key in sorted(parameters))
    return (
        hashlib.md5((secret + joined + secret).encode(), usedforsecurity=False).hexdigest().upper()
    )


def taobao_item_id(value: object) -> str | None:
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        return None
    return value


def taobao_price(value: object) -> Decimal | None:
    """Parse the listed final price (yuan, at most two decimals)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (str, int, Decimal)):
        try:
            price = Decimal(value.strip() if isinstance(value, str) else value)
        except InvalidOperation:
            return None
        if (
            price.is_finite()
            and 0 <= price <= Decimal("9999999999.99")
            and price == price.quantize(Decimal("0.01"))
        ):
            return price
    return None


def _error_code(code: object, sub_code: object = None) -> str:
    value = str(code)
    sub = str(sub_code) if sub_code is not None else ""
    if value == "7" or any(token in sub.upper() for token in ("QPS", "LIMIT", "FLOW")):
        return "rate_limited"
    if value in {"25", "27", "29"}:
        return "authorization_denied"
    if value in {"42", "43", "44", "45", "47"}:
        return "invalid_arguments"
    return "unavailable"


class TaobaoAdapter:
    def __init__(self, config: TaobaoConfig, client: httpx.AsyncClient):
        self.config = config
        self.client = client
        self.allowed_ids: set[str] = set()
        self.search_view: list[dict] = []
        self.http_attempts = 0

    def capabilities(self) -> dict:
        return {
            "search": True,
            "details": True,
            "market": "TAOBAO_CN",
            "currency": "CNY",
            "source": "taobao_tbk",
            "source_kind": "taobao_tbk",
            "protocol": "Taobao Open Platform HTTPS / router/rest",
            "methods": [SEARCH_METHOD, DETAIL_METHOD],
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

    async def _call(self, method: str, business: dict[str, str]) -> dict:
        if self.config.blockers():
            raise SourceError("authorization_denied", "; ".join(self.config.blockers()))
        if self.http_attempts >= self.config.max_http_requests:
            raise SourceError("budget_exhausted", "Taobao Union HTTP request budget exhausted")
        self.http_attempts += 1
        parameters = {
            "method": method,
            "app_key": self.config.credential("app_key"),
            "timestamp": datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S"),
            "format": "json",
            "v": "2.0",
            "sign_method": "md5",
            **business,
        }
        parameters["sign"] = taobao_signature(parameters, self.config.credential("app_secret"))
        try:
            async with self.client.stream(
                "POST",
                TAOBAO_ENDPOINT,
                data=parameters,
                headers={"Accept": "application/json", "User-Agent": "WorthPilot/0.2 (read-only)"},
                timeout=self.config.timeout_seconds,
                follow_redirects=False,
                auth=None,
            ) as response:
                if response.status_code in {401, 403}:
                    raise SourceError(
                        "authorization_denied",
                        "Taobao Union denied access; check app_key, app_secret and API permissions",
                    )
                if response.status_code == 429:
                    raise SourceError(
                        "rate_limited",
                        "Taobao Union rate limit reached; retries stopped for this round",
                        retry_after=60,
                    )
                if 300 <= response.status_code < 400:
                    raise SourceError(
                        "authorization_denied",
                        "Taobao Union response redirects; following redirects is refused",
                    )
                if response.status_code >= 500:
                    raise SourceError(
                        "unavailable", "The Taobao Union API is temporarily unavailable"
                    )
                if response.status_code != 200:
                    raise SourceError("parse_error", "Taobao Union returned an unexpected status")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > self.config.max_response_bytes:
                        raise SourceError(
                            "parse_error", "Taobao Union response exceeds the size limit"
                        )
        except httpx.TimeoutException:
            raise SourceError(
                "timeout", "Taobao Union read-only request timed out; no automatic retry"
            ) from None
        except httpx.HTTPError:
            raise SourceError(
                "unavailable", "Taobao Union read-only network request failed; no automatic retry"
            ) from None
        try:
            document = json.loads(bytes(body), parse_float=Decimal)
            check_json_depth(document)
        except (ValueError, RecursionError, UnicodeError):
            raise SourceError(
                "parse_error", "Taobao Union JSON response could not be parsed"
            ) from None
        if not isinstance(document, dict):
            raise SourceError("parse_error", "Taobao Union response must be a JSON object")
        error = document.get("error_response")
        if isinstance(error, dict):
            raise SourceError(
                _error_code(error.get("code"), error.get("sub_code")),
                "Taobao Union gateway rejected the request",
            )
        return document

    async def search(self, request: ShoppingRequest, query: str | None = None) -> list[str]:
        if (
            request.market != "TAOBAO_CN"
            or request.currency != "CNY"
            or request.category != "laptop"
        ):
            raise SourceError(
                "invalid_arguments",
                "The experimental Taobao Union integration supports only "
                "TAOBAO_CN/CNY laptop requests",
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
                "invalid_arguments", "Taobao Union search keyword is invalid or too long"
            )
        self.allowed_ids.clear()
        self.search_view = []
        document = await self._call(
            SEARCH_METHOD,
            {
                "q": keyword.strip(),
                "adzone_id": self.config.credential("adzone_id"),
                "page_no": "1",
                "page_size": str(self.config.max_candidates),
                "platform": "2",
            },
        )
        envelope = document.get(SEARCH_RESPONSE)
        if not isinstance(envelope, dict):
            raise SourceError("parse_error", "Taobao Union response is missing the search envelope")
        result = envelope.get("result_list")
        rows = result.get("map_data") if isinstance(result, dict) else None
        if rows is None:
            rows = []
        if (
            not isinstance(rows, list)
            or len(rows) > 100
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise SourceError("parse_error", "Taobao Union map_data is not a bounded product list")
        identifiers, view = [], []
        for row in rows:
            item_id = taobao_item_id(row.get("item_id"))
            if item_id is None or item_id in self.allowed_ids:
                continue
            if len(identifiers) >= self.config.max_candidates:
                break
            self.allowed_ids.add(item_id)
            identifiers.append(item_id)
            title = row.get("title")
            view.append({"id": item_id, "title": title[:300] if isinstance(title, str) else None})
        self.search_view = view
        if rows and not identifiers:
            raise SourceError(
                "evidence_insufficient",
                "Taobao Union did not return a verifiable item_id for any candidate",
            )
        return identifiers

    def restore_search(self, identifiers: list[str], request: ShoppingRequest) -> None:
        if request.market != "TAOBAO_CN" or any(
            taobao_item_id(item) != item for item in identifiers
        ):
            raise SourceError("invalid_cache", "Cached product identity or market is invalid")
        self.allowed_ids.update(identifiers)

    async def details(self, item_id: str) -> ProductCandidate:
        if not isinstance(item_id, str) or item_id not in self.allowed_ids:
            raise SourceError(
                "invalid_arguments", "Taobao item_id is not among this search's candidates"
            )
        document = await self._call(DETAIL_METHOD, {"num_iids": item_id})
        envelope = document.get(DETAIL_RESPONSE)
        if not isinstance(envelope, dict):
            raise SourceError("parse_error", "Taobao Union response is missing the detail envelope")
        results = envelope.get("results")
        rows = results.get("n_tbk_item") if isinstance(results, dict) else None
        if rows is None:
            rows = []
        if (
            not isinstance(rows, list)
            or len(rows) > 20
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise SourceError("parse_error", "Taobao Union n_tbk_item is not a bounded list")
        matches = [row for row in rows if taobao_item_id(row.get("num_iid")) == item_id]
        if len(matches) != 1:
            raise SourceError(
                "evidence_insufficient",
                "Taobao Union details do not uniquely match the item_id from this search",
            )
        row = matches[0]
        price = taobao_price(row.get("zk_final_price"))
        if price is None:
            raise SourceError(
                "evidence_insufficient",
                "Taobao Union has no valid listed price; a post-coupon price is not substituted",
            )
        title = row.get("title")
        title = title[:300] if isinstance(title, str) and title.strip() else None
        seller = row.get("nick")
        seller = seller[:200] if isinstance(seller, str) and seller.strip() else None
        facts, spec_sources, spec_excerpts = title_specs(title)
        sources = {
            "offer.source_item_id": "tbk_item_info_get_response.results.n_tbk_item[].num_iid",
            "offer.variant_id": "tbk_item_info_get_response.results.n_tbk_item[].num_iid",
            "offer.price": "tbk_item_info_get_response.results.n_tbk_item[].zk_final_price",
            "offer.currency": (
                "TAOBAO_CN/CNY market contract; the API does not return a currency field"
            ),
            "offer.url": "tbk_item_info_get_response.results.n_tbk_item[].num_iid (canonical link)",
            **spec_sources,
        }
        excerpts = {
            "offer.source_item_id": f"num_iid={item_id}",
            "offer.variant_id": f"num_iid={item_id}",
            "offer.price": f"zk_final_price={row.get('zk_final_price')}",
            "offer.currency": (
                "TAOBAO_CN/CNY market contract; the API does not return a currency field"
            ),
            "offer.url": f"num_iid={item_id}",
            **spec_excerpts,
        }
        if seller:
            sources["offer.seller"] = "tbk_item_info_get_response.results.n_tbk_item[].nick"
            excerpts["offer.seller"] = f"nick={seller}"
        try:
            return ProductCandidate(
                candidate_id="taobao:" + item_id,
                title=title,
                condition="unknown",
                offer=Offer(
                    source="taobao_tbk",
                    source_item_id=item_id,
                    variant_id=item_id,
                    market="TAOBAO_CN",
                    currency="CNY",
                    price=price,
                    url=f"https://item.taobao.com/item.htm?id={item_id}",
                    seller=seller,
                    observed_at=utcnow(),
                ),
                **facts,
                field_sources=sources,
                source_excerpts=excerpts,
            )
        except ValidationError:
            raise SourceError(
                "parse_error", "Taobao Union candidate does not satisfy the current domain contract"
            ) from None
