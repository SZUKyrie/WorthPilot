"""JD browser fallback (PRD F5): dedicated profile, search page display price only.

This is not the official JD API. It drives a dedicated browser profile (never the
user's everyday browser) over JD mainland pages only, reads the search page display
price of the listed items, and never signs in, solves captchas, retries a risk-control
page, or tries another automated entry. Every request is low-frequency, cached and
serialized; a verification page stops automation and starts a backoff window.
"""

from __future__ import annotations

import random
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from typing import Protocol
from urllib.parse import urlencode, urlsplit

from pydantic import BaseModel, ConfigDict, Field

from worthpilot.adapters import SourceError
from worthpilot.categories import get_contract, search_term
from worthpilot.domain import Offer, ProductCandidate, ShoppingRequest, utcnow
from worthpilot.intake import lexicon

JD_HOME_URL = "https://www.jd.com/"
JD_SEARCH_URL = "https://search.jd.com/Search"
ALLOWED_HOSTS = frozenset({"www.jd.com", "search.jd.com"})
MAX_KEYWORD_LENGTH = 200
MAX_TITLE_LENGTH = 300
MAX_PRICE = Decimal("9999999999.99")
MAX_HTML_BYTES = 5_000_000
CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)
CHROME_COMMANDS = ("google-chrome", "chromium", "chromium-browser", "chrome")
_SKU_PATTERN = re.compile(r"^[1-9][0-9]{0,19}$")
_PRICE_PATTERN = re.compile(r"\d[\d,]*(?:\.\d{1,2})?")
_KEYWORD_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f]|://")


def jd_search_url(keyword: str) -> str:
    return JD_SEARCH_URL + "?" + urlencode({"keyword": keyword})


def is_allowed_jd_url(url: object) -> bool:
    """Allow only HTTPS JD mainland home/search pages without userinfo or port."""
    if not isinstance(url, str) or not url:
        return False
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.hostname in ALLOWED_HOSTS
        and parts.username is None
        and parts.password is None
        and parts.port is None
    )


class JdBrowserConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = False
    profile_dir: Path | None = None
    chrome_path: str | None = None
    min_interval_seconds: float = Field(default=8.0, ge=8.0, le=60.0)
    jitter_seconds: float = Field(default=4.0, ge=0.0, le=4.0)
    cache_ttl_seconds: float = Field(default=300.0, ge=300.0, le=3600.0)
    backoff_seconds: float = Field(default=30.0, ge=30.0, le=300.0)
    max_backoff_seconds: float = Field(default=300.0, ge=30.0, le=900.0)
    max_candidates: int = Field(default=6, ge=1, le=6)
    timeout_seconds: float = Field(default=30.0, gt=0, le=60.0)

    def blockers(self) -> list[str]:
        reasons = []
        if not self.enabled:
            reasons.append("The JD browser fallback is not explicitly enabled")
        if self.profile_dir is None:
            reasons.append("A dedicated JD browser profile directory is not configured")
        return reasons


@dataclass(frozen=True)
class JdSearchItem:
    sku_id: str
    title: str
    price: Decimal
    url: str


def _classes(attrs: list[tuple[str, str | None]]) -> set[str]:
    for name, value in attrs:
        if name == "class" and value:
            return set(value.split())
    return set()


def _attr(attrs: list[tuple[str, str | None]], key: str) -> str | None:
    for name, value in attrs:
        if name == key:
            return value
    return None


def _parse_price(text: str) -> Decimal | None:
    cleaned = re.sub(r"[\s,]", "", text)
    match = _PRICE_PATTERN.search(cleaned)
    if match is None:
        return None
    tail = cleaned[match.end() : match.end() + 1]
    if tail.isdigit() or tail == ".":
        return None
    token = match.group(0)
    if "." in token and len(token.split(".", 1)[1]) > 2:
        return None
    try:
        price = Decimal(token)
    except InvalidOperation:
        return None
    if not price.is_finite() or price <= 0 or price > MAX_PRICE:
        return None
    return price.quantize(Decimal("0.01"))


_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


class _SearchPageParser(HTMLParser):
    """Collect ``li.gl-item[data-sku]`` rows with their title and display price."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[JdSearchItem] = []
        self._stack: list[dict] = []
        self._row: dict | None = None
        self._seen: set[str] = set()

    def _flags(self) -> dict[str, bool]:
        flags = {"item": False, "name": False, "price": False, "price_i": False}
        for entry in self._stack:
            for key in flags:
                flags[key] = flags[key] or entry.get(key, False)
        return flags

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = _classes(attrs)
        entry = {
            "tag": tag,
            "item": tag == "li" and "gl-item" in classes,
            "name": "p-name" in classes,
            "price": "p-price" in classes,
            "price_i": tag == "i",
        }
        if entry["item"]:
            sku = (_attr(attrs, "data-sku") or "").strip()
            self._row = {"sku": sku, "title": [], "price": [], "price_i": []}
        if tag not in _VOID_TAGS:
            self._stack.append(entry)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        return

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS:
            return
        while self._stack:
            entry = self._stack.pop()
            if entry["tag"] == tag:
                if entry["item"]:
                    self._finish_row()
                break
            if entry["item"]:
                self._finish_row()

    def handle_data(self, data: str) -> None:
        if self._row is None:
            return
        flags = self._flags()
        if flags["price"] and flags["price_i"]:
            self._row["price_i"].append(data)
        elif flags["price"]:
            self._row["price"].append(data)
        elif flags["name"]:
            self._row["title"].append(data)

    def _finish_row(self) -> None:
        row, self._row = self._row, None
        if row is None:
            return
        sku = row["sku"]
        if not _SKU_PATTERN.match(sku) or sku in self._seen:
            return
        title = " ".join("".join(row["title"]).split())[:MAX_TITLE_LENGTH]
        price_text = "".join(row["price_i"]).strip() or "".join(row["price"]).strip()
        price = _parse_price(price_text)
        if not title or price is None:
            return
        self._seen.add(sku)
        self.rows.append(
            JdSearchItem(
                sku_id=sku,
                title=title,
                price=price,
                url=f"https://item.jd.com/{sku}.html",
            )
        )


def parse_search_html(html: str) -> list[JdSearchItem]:
    parser = _SearchPageParser()
    parser.feed(html or "")
    parser.close()
    return parser.rows


def _has_any_term(html: str, key: str) -> bool:
    lowered = (html or "").lower()
    return any(term.lower() in lowered for term in lexicon()[key])


def page_has_risk_control(html: str) -> bool:
    return _has_any_term(html, "jd_risk_terms")


def page_requires_login(html: str) -> bool:
    return "passport.jd.com" in (html or "").lower() or _has_any_term(
        html, "jd_login_required_terms"
    )


def page_is_logged_in(html: str) -> bool:
    return _has_any_term(html, "jd_logged_in_terms")


class BrowserDriver(Protocol):
    def fetch(self, url: str) -> str: ...

    def open_login(self) -> bool: ...


def find_chrome(explicit: str | None) -> str | None:
    if explicit and Path(explicit).is_file():
        return explicit
    for candidate in CHROME_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    for command in CHROME_COMMANDS:
        found = shutil.which(command)
        if found:
            return found
    return None


class ChromeProfileDriver:
    """Run the dedicated profile headlessly for reads; open it for user sign-in."""

    def __init__(self, config: JdBrowserConfig):
        self.config = config

    def _profile(self) -> Path:
        if self.config.profile_dir is None:
            raise SourceError("authorization_denied", "A dedicated JD browser profile is missing")
        return self.config.profile_dir

    def _executable(self) -> str:
        executable = find_chrome(self.config.chrome_path)
        if executable is None:
            raise SourceError(
                "browser_unavailable",
                "No supported browser was found for the JD browser fallback",
            )
        return executable

    def fetch(self, url: str) -> str:
        if not is_allowed_jd_url(url):
            raise SourceError("invalid_arguments", "URL is outside the JD browser allowlist")
        executable = self._executable()
        profile = self._profile()
        profile.mkdir(parents=True, exist_ok=True)
        args = [
            executable,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            f"--user-data-dir={profile}",
            "--dump-dom",
            url,
        ]
        try:
            completed = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=self.config.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise SourceError("timeout", "The JD browser page did not load in time") from error
        except OSError as error:
            raise SourceError("browser_failed", "The dedicated browser could not start") from error
        html = completed.stdout or ""
        if len(html.encode("utf-8", "replace")) > MAX_HTML_BYTES:
            raise SourceError("response_too_large", "The JD browser page was too large to read")
        if not html.strip():
            raise SourceError("browser_failed", "The dedicated browser returned an empty page")
        return html

    def open_login(self) -> bool:
        try:
            executable = self._executable()
            profile = self._profile()
            profile.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                [
                    executable,
                    "--new-window",
                    "--no-first-run",
                    "--no-default-browser-check",
                    f"--user-data-dir={profile}",
                    JD_HOME_URL,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except (SourceError, OSError):
            return False
        return True


class JdBrowserAdapter:
    """Low-frequency, cached, serialized read-only adapter for JD search pages."""

    def __init__(
        self,
        config: JdBrowserConfig,
        driver: BrowserDriver,
        *,
        clock=time.monotonic,
        sleep=time.sleep,
        jitter=random.uniform,
    ):
        self.config = config
        self.driver = driver
        self._clock = clock
        self._sleep = sleep
        self._jitter = jitter
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, list[JdSearchItem]]] = {}
        self._items: dict[str, JdSearchItem] = {}
        self._last_request: float | None = None
        self._backoff = config.backoff_seconds
        self._backoff_until = float("-inf")
        self.requests = 0
        self.last_query: str | None = None

    def capabilities(self) -> dict:
        return {
            "search": True,
            "details": True,
            "market": "JD_CN",
            "currency": "CNY",
            "source": "jd_browser",
            "source_nature": "public_search_page_display_price",
            "price_scope": "search_page_display_price",
            "max_candidates": self.config.max_candidates,
            "exact_specs": False,
            "total_cost_guaranteed": False,
            "account_access": "not_verified",
        }

    def health(self) -> dict:
        reasons = self.config.blockers()
        return {
            "status": "blocked" if reasons else "configured_not_verified",
            "blockers": reasons,
            "network_probe": False,
        }

    def _guard(self) -> None:
        reasons = self.config.blockers()
        if reasons:
            raise SourceError("authorization_denied", "; ".join(reasons))

    def _wait(self) -> None:
        now = self._clock()
        if now < self._backoff_until:
            raise SourceError(
                "rate_limited",
                "The JD browser fallback is backing off after a verification page",
            )
        if self._last_request is not None:
            delay = (
                self._last_request
                + self.config.min_interval_seconds
                + self._jitter(0.0, self.config.jitter_seconds)
                - now
            )
            if delay > 0:
                self._sleep(delay)
        self._last_request = self._clock()

    def _fetch(self, url: str) -> str:
        self.requests += 1
        try:
            return self.driver.fetch(url)
        except SourceError:
            raise
        except Exception as error:
            raise SourceError("browser_failed", "The JD browser page could not be read") from error

    def _raise_for_page(self, html: str) -> None:
        if page_has_risk_control(html):
            self._backoff_until = self._clock() + self._backoff
            self._backoff = min(self._backoff * 2, self.config.max_backoff_seconds)
            raise SourceError(
                "captcha_or_risk_control",
                "JD showed a verification or risk-control page; automation stopped and "
                "nothing was retried",
            )
        self._backoff = self.config.backoff_seconds

    def login_state(self) -> bool:
        self._guard()
        with self._lock:
            self._wait()
            html = self._fetch(JD_HOME_URL)
            self._raise_for_page(html)
            if page_requires_login(html):
                return False
            return page_is_logged_in(html)

    def open_login_window(self) -> bool:
        self._guard()
        try:
            return bool(self.driver.open_login())
        except SourceError:
            raise
        except Exception as error:
            raise SourceError(
                "browser_failed", "The dedicated browser window could not open"
            ) from error

    def _keyword(self, request: ShoppingRequest, query: str | None) -> str:
        if request.market != "JD_CN" or request.currency != "CNY" or request.category != "laptop":
            raise SourceError(
                "invalid_arguments",
                "The JD browser fallback supports only JD_CN/CNY laptop requests",
            )
        if query is not None:
            if _KEYWORD_FORBIDDEN.search(query):
                raise SourceError("invalid_arguments", "JD search keyword is invalid")
            keyword = query.strip()
        else:
            keyword = search_term(get_contract(request.category), request.market)
        if not keyword or len(keyword) > MAX_KEYWORD_LENGTH:
            raise SourceError("invalid_arguments", "JD search keyword is invalid")
        return keyword

    def search(self, request: ShoppingRequest, query: str | None = None) -> list[str]:
        keyword = self._keyword(request, query)
        self._guard()
        with self._lock:
            cached = self._cache.get(keyword)
            if cached is not None and self._clock() - cached[0] <= self.config.cache_ttl_seconds:
                self._items = {item.sku_id: item for item in cached[1]}
                self.last_query = keyword
                return list(self._items)
            self._wait()
            html = self._fetch(jd_search_url(keyword))
            self._raise_for_page(html)
            if page_requires_login(html):
                raise SourceError(
                    "login_required",
                    "JD search page asked for sign-in; sign in in the dedicated browser "
                    "window and ask again",
                )
            items = parse_search_html(html)[: self.config.max_candidates]
            if not items:
                raise SourceError(
                    "parse_error",
                    "JD search page did not contain recognizable product rows; no prices are shown",
                )
            self._cache[keyword] = (self._clock(), items)
            self._items = {item.sku_id: item for item in items}
            self.last_query = keyword
            return list(self._items)

    def details(self, item_id: str) -> ProductCandidate:
        self._guard()
        item = self._items.get(item_id)
        if item is None:
            raise SourceError("invalid_arguments", "JD SKU is not among this search's candidates")
        return ProductCandidate(
            candidate_id=item.sku_id,
            title=item.title,
            offer=Offer(
                source="jd_browser",
                source_item_id=item.sku_id,
                variant_id=item.sku_id,
                market="JD_CN",
                currency="CNY",
                price=item.price,
                url=item.url,
                observed_at=utcnow(),
            ),
            field_sources={
                "offer.price": "search.jd.com .p-price i (search page display price)",
                "offer.url": "search.jd.com li.gl-item data-sku",
            },
            source_excerpts={
                "offer.price": (
                    f"search page display price={item.price} (not coupon or final price)"
                ),
                "offer.url": item.url,
            },
        )


__all__ = [
    "ALLOWED_HOSTS",
    "BrowserDriver",
    "ChromeProfileDriver",
    "JD_HOME_URL",
    "JD_SEARCH_URL",
    "JdBrowserAdapter",
    "JdBrowserConfig",
    "JdSearchItem",
    "find_chrome",
    "is_allowed_jd_url",
    "jd_search_url",
    "page_has_risk_control",
    "page_is_logged_in",
    "page_requires_login",
    "parse_search_html",
]
