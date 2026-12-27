"""Price watch tasks and notifications (PRD F8).

A watch is a per-user, per-item target price. The scheduler checks due watches
through an injected price fetcher, records a neutral notification when the
current price reaches the target, deduplicates by watch and collection day,
and retries failed deliveries through the send log until the attempt limit.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import Field

from worthpilot.domain import Contract

if TYPE_CHECKING:
    from worthpilot.config import Settings
    from worthpilot.persistence import Repository

MAX_NOTIFICATION_ATTEMPTS = 3
WATCH_CURRENCIES = ("USD", "CNY")

WatchStatus = Literal["active", "paused", "expired", "cancelled"]
WATCH_STATUSES = ("active", "paused", "expired", "cancelled")


class NotificationError(Exception):
    """Raised by a notification channel when delivery fails."""


class PriceQuote(Contract):
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str
    source: str
    source_item_id: str
    observed_at: datetime
    url: str
    title: str | None = None


class NotificationChannel(Protocol):
    async def send(self, notification: dict) -> None: ...


class InboxChannel:
    """Stable in-app channel: the persisted send-log row is the inbox item."""

    async def send(self, notification: dict) -> None:
        return None


PriceFetcher = Callable[[dict], Awaitable[PriceQuote]]


def as_utc(value: datetime | str | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def notification_dedupe_key(watch_id: str, observed_at: datetime | str) -> str:
    return f"{watch_id}:{as_utc(observed_at).date().isoformat()}"


def notification_message(
    *,
    title: str,
    target_price,
    current_price,
    currency: str,
    source: str,
    collected_at: datetime | str,
    url: str,
) -> str:
    """Build a plain notification: facts only, no promotional copy."""
    target = Decimal(str(target_price)).quantize(Decimal("0.01"))
    current = Decimal(str(current_price)).quantize(Decimal("0.01"))
    return "\n".join(
        [
            f"Product: {title}",
            f"Target price: {currency} {target:.2f}",
            f"Current price: {currency} {current:.2f}",
            f"Source: {source}",
            f"Collected at: {as_utc(collected_at).isoformat()}",
            f"Link: {url}",
        ]
    )


async def _attempt(
    channel: NotificationChannel,
    repository: Repository,
    notification: dict,
    summary: dict,
    max_attempts: int,
) -> None:
    try:
        await channel.send(notification)
    except Exception as error:
        repository.notification_failed(notification["id"], str(error), max_attempts)
        summary["failed"] += 1
    else:
        repository.notification_sent(notification["id"])
        summary["notified"] += 1


async def run_scheduler(
    repository: Repository,
    *,
    fetch_price: PriceFetcher,
    channel: NotificationChannel | None = None,
    now: datetime | None = None,
    max_attempts: int = MAX_NOTIFICATION_ATTEMPTS,
) -> dict:
    """Run one scheduler pass: expire, retry pending, check due watches."""
    moment = as_utc(now)
    channel = channel or InboxChannel()
    summary = {
        "expired": len(repository.expire_watches(moment)),
        "checked": 0,
        "notified": 0,
        "duplicates": 0,
        "failed": 0,
        "errors": 0,
    }
    attempted: set[int] = set()
    for notification in repository.pending_notifications():
        if notification["attempts"] >= max_attempts:
            continue
        attempted.add(notification["id"])
        await _attempt(channel, repository, notification, summary, max_attempts)

    for watch in repository.due_watches(moment):
        summary["checked"] += 1
        try:
            quote = PriceQuote.model_validate(await fetch_price(watch))
        except Exception:
            summary["errors"] += 1
            continue
        repository.touch_watch(watch["id"], price=quote.price, observed_at=quote.observed_at)
        if quote.currency != watch["currency"]:
            continue
        if quote.source != watch["source"] or quote.source_item_id != watch["source_item_id"]:
            summary["errors"] += 1
            continue
        if quote.price > Decimal(watch["target_price"]):
            continue
        title = quote.title or watch["title"]
        url = quote.url or watch["url"]
        message = notification_message(
            title=title,
            target_price=watch["target_price"],
            current_price=quote.price,
            currency=watch["currency"],
            source=watch["source"],
            collected_at=quote.observed_at,
            url=url,
        )
        notification = repository.open_notification(
            watch["id"],
            current_price=quote.price,
            observed_at=quote.observed_at,
            title=title,
            url=url,
            message=message,
        )
        if notification is None or notification["id"] in attempted:
            summary["duplicates"] += 1
            continue
        attempted.add(notification["id"])
        await _attempt(channel, repository, notification, summary, max_attempts)
    return summary


def _live_adapter(settings: Settings, client):
    from worthpilot.adapters import EbayAdapter
    from worthpilot.bestbuy import BestBuyAdapter
    from worthpilot.jd import JdAdapter
    from worthpilot.pdd import PddAdapter
    from worthpilot.shop import ShopAdapter
    from worthpilot.taobao import TaobaoAdapter

    if settings.live_source == "shop":
        return ShopAdapter(settings, client)
    if settings.live_source == "jd":
        return JdAdapter(settings.jd_config(), client)
    if settings.live_source == "bestbuy":
        return BestBuyAdapter(settings.bestbuy_config(), client)
    if settings.live_source == "pdd":
        return PddAdapter(settings.pdd_config(), client)
    if settings.live_source == "taobao":
        return TaobaoAdapter(settings.taobao_config(), client)
    return EbayAdapter(settings, client)


async def live_price_fetcher(settings: Settings, watch: dict) -> PriceQuote:
    """Read the current price for a watch through the configured live source.

    Synthetic demo data never drives real price alerts, so demo mode raises a
    source error that the scheduler records without notifying.
    """
    import httpx

    from worthpilot.adapters import SourceError

    source_settings = settings.for_market(watch["market"])
    if source_settings.data_mode != "live":
        raise SourceError("configuration_blocked", "Price watch checks require live data mode")
    blockers = source_settings.blockers()
    if blockers:
        raise SourceError("configuration_blocked", "; ".join(blockers))
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        candidate = await _live_adapter(source_settings, client).details(watch["source_item_id"])
    offer = candidate.offer
    return PriceQuote(
        price=offer.price,
        currency=offer.currency,
        source=offer.source,
        source_item_id=offer.source_item_id,
        observed_at=offer.observed_at or datetime.now(UTC),
        url=offer.url or watch["url"],
        title=candidate.title or watch["title"],
    )


async def run_watch_scheduler(
    repository: Repository,
    settings: Settings,
    *,
    channel: NotificationChannel | None = None,
    now: datetime | None = None,
) -> dict:
    async def fetch(watch: dict) -> PriceQuote:
        return await live_price_fetcher(settings, watch)

    return await run_scheduler(repository, fetch_price=fetch, channel=channel, now=now)


__all__ = [
    "InboxChannel",
    "MAX_NOTIFICATION_ATTEMPTS",
    "NotificationChannel",
    "NotificationError",
    "PriceFetcher",
    "PriceQuote",
    "WATCH_STATUSES",
    "WatchStatus",
    "as_utc",
    "live_price_fetcher",
    "notification_dedupe_key",
    "notification_message",
    "run_scheduler",
    "run_watch_scheduler",
]
