import hashlib
import json
import os
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from worthpilot.adapters import SourceError, check_json_depth
from worthpilot.categories import get_contract, search_term
from worthpilot.domain import Offer, ProductCandidate, ShoppingRequest

JD_ENDPOINT = "https://api.jd.com/routerjson"
JD_METHOD = "jd.union.open.goods.query"
JD_RESPONSE = "jd_union_open_goods_query_responce"


class JdConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    endpoint: Literal["https://api.jd.com/routerjson"] | None = None
    app_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    app_secret: SecretStr | None = Field(default=None, repr=False, exclude=True)
    access_token: SecretStr | None = Field(default=None, repr=False, exclude=True)
    app_key_env: str = Field(default="JD_APP_KEY", pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    app_secret_env: str = Field(default="JD_APP_SECRET", pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    access_token_env: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    allow_calls: bool = False
    access_approved: bool = False
    scene2_approved: bool = False
    storage_approved: bool = False
    timeout_seconds: float = Field(default=15, gt=0, le=15)
    max_http_requests: int = Field(default=12, ge=1, le=12)
    max_candidates: int = Field(default=6, ge=1, le=6)
    max_response_bytes: int = Field(default=1_000_000, ge=1024, le=1_000_000)

    def credential(self, name: str) -> str:
        explicit = getattr(self, name)
        if explicit is not None:
            return explicit.get_secret_value()
        reference = getattr(self, f"{name}_env")
        return os.environ.get(reference, "") if reference else ""

    def blockers(self) -> list[str]:
        reasons = []
        if self.endpoint is None:
            reasons.append("The official JD production endpoint is not explicitly configured")
        if not self.allow_calls:
            reasons.append("JD read-only network calls are not explicitly allowed")
        if not self.access_approved:
            reasons.append("Permission for the goods.query API is not confirmed")
        if not self.scene2_approved:
            reasons.append("Permission for the sceneId=2 exact JD SKU scenario is not confirmed")
        if not self.storage_approved:
            reasons.append(
                "Permission and retention period for storing minimal JD facts and evidence "
                "are not confirmed"
            )
        if not self.credential("app_key") or not self.credential("app_secret"):
            reasons.append("JD application credentials are missing")
        if self.access_token_env and not self.credential("access_token"):
            reasons.append(
                "The explicitly referenced JD access_token environment variable is empty"
            )
        return reasons


def jd_signature(parameters: dict[str, str], secret: str) -> str:
    joined = "".join(key + parameters[key] for key in sorted(parameters) if key != "sign")
    return (
        hashlib.md5((secret + joined + secret).encode(), usedforsecurity=False).hexdigest().upper()
    )


def jd_product_url(value: object) -> tuple[str, str] | None:
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\s\\]", value):
        return None
    if value.startswith("item.jd.com/"):
        value = "https://" + value
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.hostname != "item.jd.com"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is not None
            or parsed.query
            or parsed.fragment
        ):
            return None
        matched = re.fullmatch(r"/([1-9][0-9]{0,19})\.html", parsed.path)
    except ValueError:
        return None
    if not matched:
        return None
    sku_id = matched.group(1)
    return sku_id, f"https://item.jd.com/{sku_id}.html"


def _json_document(value: str | bytes) -> object:
    try:
        document = json.loads(value, parse_float=Decimal)
        check_json_depth(document)
        return document
    except (ValueError, RecursionError, UnicodeError):
        raise SourceError("parse_error", "JD JSON response could not be parsed") from None


def _error_code(code: object, gateway: bool = False) -> str:
    value = str(code)
    if gateway:
        if value in {"2", "51", "2000"}:
            return "rate_limited"
        if value in {"11", "12", "18", "19", "20", "21", "24", "64", "79", "80", "88", "89"}:
            return "authorization_denied"
        if value in {"4", "5", "7", "8", "14", "15", "61", "62", "63"}:
            return "invalid_arguments"
    else:
        if value == "429":
            return "rate_limited"
        if value in {"403", "408", "410"}:
            return "authorization_denied"
        if value in {"202", "401", "411"}:
            return "invalid_arguments"
    return "unavailable"


class JdAdapter:
    def __init__(self, config: JdConfig, client: httpx.AsyncClient):
        self.config = config
        self.client = client
        self.allowed_ids: set[str] = set()
        self.search_view: list[dict] = []
        self.search_notices: list[dict] = []
        self.http_attempts = 0

    def capabilities(self) -> dict:
        return {
            "search": True,
            "details": True,
            "market": "JD_CN",
            "currency": "CNY",
            "source": "jd_union",
            "source_kind": "jd_authorized",
            "protocol": "JOS HTTPS / routerjson",
            "methods": [JD_METHOD],
            "scene_id": 2,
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

    async def _query(self, goods_request: dict) -> list[dict]:
        if self.config.blockers():
            raise SourceError("authorization_denied", "; ".join(self.config.blockers()))
        if self.http_attempts >= self.config.max_http_requests:
            raise SourceError("budget_exhausted", "JD HTTP request budget exhausted")
        self.http_attempts += 1
        parameters = {
            "method": JD_METHOD,
            "app_key": self.config.credential("app_key"),
            "timestamp": datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S"),
            "v": "1.0",
            "360buy_param_json": json.dumps(
                {"goodsReqDTO": goods_request}, ensure_ascii=False, separators=(",", ":")
            ),
        }
        token = self.config.credential("access_token")
        if token:
            parameters["access_token"] = token
        parameters["sign"] = jd_signature(parameters, self.config.credential("app_secret"))
        try:
            async with self.client.stream(
                "POST",
                self.config.endpoint,
                data=parameters,
                headers={"Accept": "application/json", "User-Agent": "WorthPilot/0.2 (read-only)"},
                timeout=self.config.timeout_seconds,
                follow_redirects=False,
                auth=None,
            ) as response:
                if response.status_code in {401, 403}:
                    raise SourceError(
                        "authorization_denied",
                        "JD denied access; check application and scenario permissions",
                    )
                if response.status_code == 429:
                    raise SourceError(
                        "rate_limited",
                        "JD rate limit reached; retries stopped for this round",
                        retry_after=60,
                    )
                if 300 <= response.status_code < 400:
                    raise SourceError(
                        "authorization_denied",
                        "JD response redirects; following redirects and logging in are refused",
                    )
                if response.status_code != 200:
                    raise SourceError(
                        "unavailable", "The official JD API is temporarily unavailable"
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > self.config.max_response_bytes:
                        raise SourceError("parse_error", "JD response exceeds the size limit")
        except httpx.TimeoutException:
            raise SourceError(
                "timeout", "JD read-only request timed out; no automatic retry"
            ) from None
        except httpx.HTTPError:
            raise SourceError(
                "unavailable", "JD read-only network request failed; no automatic retry"
            ) from None
        document = _json_document(bytes(body))
        if not isinstance(document, dict):
            raise SourceError("parse_error", "JD response must be a JSON object")
        gateway_error = document.get("error_response")
        if isinstance(gateway_error, dict):
            raise SourceError(
                _error_code(gateway_error.get("code"), True), "JD gateway rejected the request"
            )
        envelope = document.get(JD_RESPONSE)
        if not isinstance(envelope, dict):
            if "code" in document:
                raise SourceError(
                    _error_code(document["code"], True), "JD gateway returned an error"
                )
            raise SourceError("parse_error", "JD response is missing the official method envelope")
        if "code" in envelope and str(envelope["code"]) != "0":
            raise SourceError(
                _error_code(envelope["code"], True), "JD method gateway returned an error"
            )
        result = envelope.get("queryResult")
        if isinstance(result, str):
            result = _json_document(result)
        if not isinstance(result, dict):
            raise SourceError("parse_error", "JD response is missing queryResult")
        code = str(result.get("code"))
        if code == "201":
            return []
        if code != "200":
            raise SourceError(
                _error_code(code), "JD product query returned a business error; no automatic retry"
            )
        rows = result.get("data")
        if isinstance(rows, dict) and set(rows) == {"goodsResp"}:
            rows = rows["goodsResp"]
            if isinstance(rows, dict):
                rows = [rows]
        if (
            not isinstance(rows, list)
            or len(rows) > 30
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise SourceError("parse_error", "JD data is not a bounded product list")
        return rows

    async def search(self, request: ShoppingRequest, query: str | None = None) -> list[str]:
        if request.market != "JD_CN" or request.currency != "CNY" or request.category != "laptop":
            raise SourceError(
                "invalid_arguments",
                "The experimental JD integration supports only JD_CN/CNY laptop requests",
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
            raise SourceError("invalid_arguments", "JD search keyword is invalid or too long")
        self.allowed_ids.clear()
        self.search_view = []
        self.search_notices = []
        rows = await self._query(
            {
                "sceneId": 2,
                "keyword": keyword.strip(),
                "pageIndex": 1,
                "pageSize": self.config.max_candidates,
            }
        )
        items = []
        rejected = 0
        for row in rows:
            link = jd_product_url(row.get("materialUrl"))
            if link is None or not self._consistent_sku(row, link[0]):
                rejected += 1
                continue
            sku_id, url = link
            if sku_id in self.allowed_ids or len(items) >= self.config.max_candidates:
                continue
            self.allowed_ids.add(sku_id)
            title = row.get("skuName")
            items.append(
                {
                    "id": sku_id,
                    "title": title[:200] if isinstance(title, str) else None,
                    "url": url,
                }
            )
        self.search_notices = [{"code": "non_exact_sku_rejected", "count": rejected}]
        self.search_view = [
            {
                **item,
                "rejected_non_exact_sku": rejected,
                "notice": (
                    "Titles are search hints, not specification evidence; "
                    "a Union itemId is not a JD SKU"
                ),
            }
            for item in items
        ]
        if rows and not items:
            raise SourceError(
                "evidence_insufficient", "JD did not return a verifiable exact main-site SKU link"
            )
        return [item["id"] for item in items]

    @staticmethod
    def _consistent_sku(row: dict, sku_id: str) -> bool:
        value = row.get("skuId")
        return value is None or (type(value) in {int, str} and str(value) == sku_id)

    def restore_search(self, identifiers: list[str], request: ShoppingRequest) -> None:
        if request.market != "JD_CN" or any(
            not identifier.isascii() or not identifier.isdigit() or len(identifier) > 20
            for identifier in identifiers
        ):
            raise SourceError("invalid_cache", "Cached product identity or market is invalid")
        self.allowed_ids.update(identifiers)

    async def details(self, item_id: str) -> ProductCandidate:
        if not isinstance(item_id, str) or item_id not in self.allowed_ids:
            raise SourceError("invalid_arguments", "JD SKU is not among this search's candidates")
        rows = await self._query({"sceneId": 2, "skuIds": [int(item_id)]})
        matches = []
        for row in rows:
            link = jd_product_url(row.get("materialUrl"))
            if link and link[0] == item_id and self._consistent_sku(row, item_id):
                matches.append((row, link[1]))
        if len(matches) != 1:
            raise SourceError(
                "evidence_insufficient",
                "JD details do not uniquely match the exact SKU from this search",
            )
        row, url = matches[0]
        price_info = row.get("priceInfo")
        amount = price_info.get("price") if isinstance(price_info, dict) else None
        try:
            if type(amount) not in {str, int, Decimal}:
                raise ValueError
            price = Decimal(amount)
            if not price.is_finite() or price < 0 or price > Decimal("9999999999.99"):
                raise ValueError
            if price != price.quantize(Decimal("0.01")):
                raise ValueError
        except (InvalidOperation, ValueError):
            raise SourceError(
                "evidence_insufficient",
                "JD has no valid listed price; a post-coupon price is not substituted",
            ) from None
        brand = row.get("brandName")
        brand = brand[:200] if isinstance(brand, str) and brand.strip() else None
        shop_info = row.get("shopInfo")
        seller = shop_info.get("shopName") if isinstance(shop_info, dict) else None
        seller = seller[:200] if isinstance(seller, str) and seller.strip() else None
        sources = {
            "offer.source_item_id": "queryResult.data.materialUrl (sceneId=2 exact SKU path)",
            "offer.variant_id": "queryResult.data.materialUrl (sceneId=2 exact SKU path)",
            "offer.url": "queryResult.data.materialUrl (normalized HTTPS)",
            "offer.price": "queryResult.data.priceInfo.price",
            "offer.currency": "JD_CN/CNY market contract; not a response currency field",
        }
        excerpts = {
            "offer.source_item_id": f"materialUrl={url}",
            "offer.variant_id": f"materialUrl={url}",
            "offer.url": f"materialUrl={url}",
            "offer.price": f"priceInfo.price={price}",
            "offer.currency": "JD_CN/CNY market contract; the API does not return a currency field",
        }
        if brand:
            sources["brand"] = "queryResult.data.brandName"
            excerpts["brand"] = f"brandName={brand}"
        if seller:
            sources["offer.seller"] = "queryResult.data.shopInfo.shopName"
            excerpts["offer.seller"] = f"shopInfo.shopName={seller}"
        try:
            return ProductCandidate(
                candidate_id=item_id,
                title=row["skuName"][:300] if isinstance(row.get("skuName"), str) else None,
                brand=brand,
                offer=Offer(
                    source="jd_union",
                    source_item_id=item_id,
                    variant_id=item_id,
                    market="JD_CN",
                    currency="CNY",
                    price=price,
                    url=url,
                    seller=seller,
                ),
                field_sources=sources,
                source_excerpts=excerpts,
            )
        except ValidationError:
            raise SourceError(
                "parse_error", "JD candidate does not satisfy the current domain contract"
            ) from None
