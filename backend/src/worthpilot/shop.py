import ipaddress
import json
import re
from decimal import Decimal
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import httpx
from pydantic import ValidationError

from worthpilot.adapters import SourceError, capacity, check_json_depth
from worthpilot.categories import get_contract, shop_query
from worthpilot.config import Settings
from worthpilot.domain import Offer, ProductCandidate, ShoppingRequest, utcnow

ENDPOINT = "https://mcp.shop.com/"
PROTOCOL = "2026-07-28"


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"br", "p", "div", "li", "tr", "td"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        if tag in {"p", "div", "li", "tr", "td"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def merchant_url(value, seller_url, variant_id) -> str | None:
    if not isinstance(value, str) or len(value) > 4096:
        return None
    try:
        parsed, seller = urlsplit(value), urlsplit(seller_url or "")
        host = parsed.hostname or ""
        if (
            parsed.scheme != "https"
            or seller.scheme != "https"
            or host != seller.hostname
            or "." not in host
            or not re.fullmatch(r"[a-z0-9.-]+", host)
            or host.endswith((".local", ".localhost", ".internal", ".test", ".invalid"))
            or parsed.username
            or parsed.password
            or parsed.port not in {None, 443}
            or not re.fullmatch(r"/products/[A-Za-z0-9_%.-]+/?", parsed.path)
        ):
            return None
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            return None
        variants = [entry for key, entry in parse_qsl(parsed.query) if key == "variant"]
        expected = variant_id.rsplit("/", 1)[-1]
        if variants != [expected] or not expected.isdigit():
            return None
        return urlunsplit(("https", host, parsed.path, parsed.query, ""))
    except (TypeError, ValueError):
        return None


def variant_specs(variant: dict) -> tuple[dict, dict]:
    parser = PlainText()
    description = variant.get("description", {})
    raw = description.get("plain", "") if isinstance(description, dict) else ""
    parser.feed(raw[:30000] if isinstance(raw, str) else "")
    text = "\n".join(" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    values: dict[str, set[int]] = {"ram_gb": set(), "storage_gb": set()}
    excerpts: dict[str, list[str]] = {field: [] for field in values}
    ambiguous = set()
    patterns = {
        "ram_gb": r"(?:RAM|Memory)",
        "storage_gb": r"(?:Storage|SSD(?:\s+Capacity)?|Hard\s+Drive(?:\s+Capacity)?)",
    }
    for field, label in patterns.items():
        pattern = rf"\b{label}[ \t]*[:=–-]?[ \t]*(\d+(?:\.\d+)?[ \t]*(?:GB|TB))\b"
        reverse = rf"\b(\d+(?:\.\d+)?[ \t]*(?:GB|TB))[ \t]*{label}\b(?![ \t]*[:=])"
        for expression in (pattern, reverse):
            for match in re.finditer(expression, text, re.IGNORECASE):
                before = text[max(0, match.start() - 40) : match.start()]
                after = text[match.end() : match.end() + 40]
                if re.search(
                    r"\d+(?:\.\d+)?[ \t]*(?:GB|TB)?[ \t]*(?:-|–|/|to|or)[ \t]*$",
                    before,
                    re.IGNORECASE,
                ) or re.match(
                    r"[ \t]*(?:-|–|/|to|or)[ \t]*\d+(?:\.\d+)?[ \t]*(?:GB|TB)\b",
                    after,
                    re.IGNORECASE,
                ):
                    ambiguous.add(field)
                parsed = capacity(match.group(1))
                if parsed is not None:
                    values[field].add(parsed)
                    excerpts[field].append("variant.description.plain: " + match.group(0)[:150])
    options = variant.get("options", [])
    if isinstance(options, list):
        for option in options[:30]:
            if not isinstance(option, dict):
                continue
            for field, label in patterns.items():
                if re.fullmatch(label, str(option.get("name", "")), re.IGNORECASE):
                    parsed = capacity(str(option.get("label", "")))
                    if parsed is not None:
                        values[field].add(parsed)
                        excerpts[field].append(
                            f"variant.options.{option['name']}: {option['label']}"[:200]
                        )
    facts = {
        field: next(iter(numbers)) if len(numbers) == 1 and field not in ambiguous else None
        for field, numbers in values.items()
    }
    if facts["ram_gb"] is not None and facts["ram_gb"] > 1024:
        facts["ram_gb"] = None
    return facts, {field: " | ".join(parts[:4])[:600] for field, parts in excerpts.items() if parts}


def structured_document(result: dict) -> dict:
    """Prefer MCP structuredContent; fall back to a single JSON text block."""
    structured = result.get("structuredContent")
    if structured is not None:
        if not isinstance(structured, dict):
            raise SourceError("parse_error", "Shop structured content is not an object")
        return structured
    texts = [
        block["text"]
        for block in result.get("content", [])
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    ]
    if len(texts) != 1:
        raise SourceError("parse_error", "Shop returned an unexpected content structure")
    try:
        document = json.loads(texts[0])
    except ValueError as error:
        raise SourceError("parse_error", "Shop text content is not JSON") from error
    if not isinstance(document, dict):
        raise SourceError("parse_error", "Shop content is not an object")
    return document


class ShopAdapter:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client
        self.allowed_ids: set[str] = set()
        self.search_view: list[dict] = []
        self.filters: dict = {}
        self.request: ShoppingRequest | None = None

    def capabilities(self) -> dict:
        return {
            "search": True,
            "details": True,
            "market": "SHOP_US",
            "currency": "USD",
            "source_nature": "shop_public_catalog",
            "max_candidates": 6,
            "total_cost_guaranteed": False,
        }

    def health(self) -> dict:
        return {
            "status": "configured_not_verified" if self.settings.allow_shop_calls else "blocked",
            "network_probe": False,
        }

    async def call(self, name: str, catalog: dict) -> dict:
        if not self.settings.allow_shop_calls:
            raise SourceError(
                "authorization_denied", "Shop read-only network access is not enabled"
            )
        if name not in {"search_catalog", "get_product"}:
            raise SourceError(
                "invalid_arguments", "Only catalog search and detail reads are allowed"
            )
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": {"catalog": catalog},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": PROTOCOL,
                    "io.modelcontextprotocol/clientInfo": {
                        "name": "worthpilot",
                        "version": "0.2.0",
                    },
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL,
            "Mcp-Method": "tools/call",
            "Mcp-Name": name,
            "User-Agent": "WorthPilot/0.2 (read-only product research)",
        }
        try:
            async with self.client.stream(
                "POST",
                ENDPOINT,
                json=body,
                headers=headers,
                timeout=self.settings.tool_timeout_seconds,
                follow_redirects=False,
            ) as response:
                if response.status_code in {401, 403}:
                    raise SourceError(
                        "authorization_denied",
                        "Shop denied access; restrictions will not be bypassed",
                    )
                if response.status_code == 429:
                    raise SourceError(
                        "rate_limited",
                        "Shop rate limit reached; further lookup stopped",
                        retry_after=60,
                    )
                if response.status_code >= 500:
                    raise SourceError("unavailable", "Shop catalog is temporarily unavailable")
                if response.status_code != 200:
                    raise SourceError(
                        "parse_error",
                        "Shop returned an unexpected status; redirects are not followed",
                    )
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > 1_000_000:
                        raise SourceError("parse_error", "Shop response exceeds the 1 MB limit")
            envelope = json.loads(content)
            check_json_depth(envelope)
            result = envelope.get("result")
            if envelope.get("error") or not isinstance(result, dict) or result.get("isError"):
                raise SourceError(
                    "unavailable", "Shop tool returned an error; no simulated products were used"
                )
            document = structured_document(result)
            check_json_depth(document)
            messages = document.get("messages", [])
            if not isinstance(messages, list) or any(
                not isinstance(message, dict)
                or message.get("type") != "info"
                or message.get("code") not in {"price_filter_applied"}
                for message in messages
            ):
                raise SourceError(
                    "source_notice",
                    "Shop reported an unrecognized filter or result restriction; "
                    "rejected conservatively",
                )
            return document
        except httpx.TimeoutException as error:
            raise SourceError("timeout", "Shop read timed out") from error
        except httpx.HTTPError as error:
            raise SourceError("unavailable", "Shop network read failed") from error
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError) as error:
            raise SourceError(
                "parse_error", "Shop response structure could not be validated"
            ) from error

    async def search(self, request: ShoppingRequest, query: str | None = None) -> list[str]:
        if request.market != "SHOP_US" or request.currency != "USD":
            raise SourceError(
                "invalid_arguments",
                "Shop currently supports only an explicitly selected US market / USD",
            )
        self.filters = {"condition": ["new"]} if request.condition == "new" else {}
        if request.budget is not None:
            self.filters["price"] = {"max": int(request.budget * 100)}
        self.request = request
        contract = get_contract(request.category)
        if contract is None:
            raise SourceError("invalid_arguments", "Unsupported product category")
        result = await self.call(
            "search_catalog",
            {
                "query": query or shop_query(contract, request),
                "context": {"address_country": "US", "currency": "USD"},
                "filters": self.filters,
                "pagination": {"limit": 6},
            },
        )
        products = result.get("products")
        if not isinstance(products, list):
            raise SourceError("parse_error", "Shop response is missing the product list")
        identifiers, view = [], []
        for product in products[:6]:
            identifier = product.get("id") if isinstance(product, dict) else None
            if not isinstance(identifier, str) or not re.fullmatch(
                r"gid://shopify/p/[A-Za-z0-9_-]{1,180}", identifier
            ):
                raise SourceError("parse_error", "Shop product identity could not be validated")
            if identifier not in identifiers:
                identifiers.append(identifier)
                view.append({"id": identifier, "title": str(product.get("title", ""))[:300]})
        self.allowed_ids.update(identifiers)
        self.search_view = view
        return identifiers

    def restore_search(self, identifiers: list[str], request: ShoppingRequest) -> None:
        if request.market != "SHOP_US" or any(
            not re.fullmatch(r"gid://shopify/p/[A-Za-z0-9_-]{1,180}", identifier)
            for identifier in identifiers
        ):
            raise SourceError("invalid_cache", "Cached product identity or market is invalid")
        self.filters = {"condition": ["new"]} if request.condition == "new" else {}
        if request.budget is not None:
            self.filters["price"] = {"max": int(request.budget * 100)}
        self.request = request
        self.allowed_ids.update(identifiers)

    @staticmethod
    def variant_rank(candidate: ProductCandidate, request: ShoppingRequest | None) -> tuple:
        """Deterministic request-aware ordering; never guesses missing specifications."""
        offer = candidate.offer
        satisfies = True
        if request is not None:
            satisfies = candidate.condition == "new" if request.condition == "new" else True
            contract = get_contract(request.category)
            for requirement in contract.requirements if contract is not None else ():
                actual = getattr(candidate, requirement.candidate_field)
                satisfies = (
                    satisfies
                    and actual is not None
                    and actual >= getattr(request, requirement.request_field)
                )
            if request.budget is not None and request.budget_basis == "item":
                satisfies = satisfies and offer.price <= request.budget
        return (
            not satisfies,
            offer.available is not True,
            candidate.ram_gb is None or candidate.storage_gb is None,
            offer.price,
            candidate.candidate_id,
        )

    async def details(self, item_id: str, variant_id: str | None = None) -> ProductCandidate:
        if item_id not in self.allowed_ids:
            raise SourceError(
                "invalid_arguments", "Only product IDs returned by this search can be read"
            )
        if variant_id is not None and not re.fullmatch(
            r"gid://shopify/ProductVariant/\d{1,30}", variant_id
        ):
            raise SourceError("invalid_arguments", "Requested variant ID is not a Shop variant ID")
        result = await self.call(
            "get_product",
            {
                "id": item_id,
                "context": {"address_country": "US", "currency": "USD"},
                "filters": self.filters,
            },
        )
        observed = utcnow()
        try:
            product = result["product"]
            if product["id"] != item_id:
                raise SourceError("parse_error", "Shop detail product identity does not match")
            variants = product["variants"]
            if not isinstance(variants, list):
                raise SourceError("parse_error", "Shop did not return a specific variant list")
            candidates = []
            for variant in variants[:12]:
                variant_id_value = variant["id"]
                if not re.fullmatch(r"gid://shopify/ProductVariant/\d{1,30}", variant_id_value):
                    continue
                price = variant["price"]
                if price["currency"] != "USD" or type(price["amount"]) is not int:
                    continue
                specs, excerpts = variant_specs(variant)
                seller = variant.get("seller", {})
                url = merchant_url(variant.get("url"), seller.get("url"), variant_id_value)
                if not url:
                    continue
                condition = variant.get("condition", [])
                available = variant.get("availability", {}).get("available")
                candidates.append(
                    ProductCandidate(
                        candidate_id="shop:" + variant_id_value,
                        title=str(product.get("title", ""))[:300] or None,
                        **specs,
                        condition="new"
                        if condition == ["new"]
                        else "used"
                        if condition == ["secondhand"]
                        else "unknown",
                        source_excerpts=excerpts,
                        offer=Offer(
                            source="shop_catalog",
                            source_item_id=item_id,
                            variant_id=variant_id_value,
                            market="SHOP_US",
                            currency="USD",
                            price=Decimal(price["amount"]) / Decimal(100),
                            url=url,
                            seller=str(seller.get("name", ""))[:200] or None,
                            available=available if type(available) is bool else None,
                            observed_at=observed,
                        ),
                    )
                )
            if not candidates:
                raise SourceError(
                    "parse_error", "Shop has no verifiable specific USD SKU and merchant link"
                )
            if variant_id is not None:
                chosen = next(
                    (item for item in candidates if item.offer.variant_id == variant_id), None
                )
                if chosen is None:
                    raise SourceError(
                        "parse_error", "Shop detail did not contain the requested variant ID"
                    )
                selection = f"requested variant {variant_id} verified"
            else:
                chosen = min(candidates, key=lambda item: self.variant_rank(item, self.request))
                selection = "selected by deterministic request-aware ranking"
            chosen.source_excerpts = {
                **chosen.source_excerpts,
                "variant_selection": f"{selection}; {len(candidates)} verifiable variant(s) read",
            }
            return chosen
        except (KeyError, TypeError, AttributeError, ValidationError) as error:
            raise SourceError("parse_error", "Shop detail fields could not be validated") from error
