"""Consent-gated JD browser fallback (PRD F5).

When the official JD API entry is blocked (credentials or approvals missing), WorthPilot
asks for the ``jd_browser_access`` consent first. Only after the user grants it does the
fallback use a dedicated browser profile over JD mainland pages and read the search page
display price only. It never uses the user's everyday browser, never signs in, never
solves a captcha or risk-control page, never retries a verification page, and never
tries another automated entry when consent is denied.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from pydantic import ValidationError

from worthpilot.adapters import SourceError
from worthpilot.categories import get_contract, search_term
from worthpilot.domain import ShoppingRequest

if TYPE_CHECKING:
    from worthpilot.config import Settings

JD_BROWSER_PROMPT = (
    "The JD official API entry is not configured, so WorthPilot can fall back to a "
    "dedicated browser profile that reads JD mainland search page display prices only. "
    "Would you like me to use the JD browser fallback?"
)
JD_BROWSER_DENY_REPLY = (
    "Consent declined. The JD browser fallback is stopped: no browser is used and no "
    "other automated entry is tried."
)
JD_BROWSER_STOPPED_REPLY = (
    "Understood. The JD browser fallback is stopped: no browser is used and no other "
    "automated entry is tried."
)
BLOCKED_REPLIES: dict[str, str] = {
    "demo": "Demo mode does not open the JD browser. No prices are shown.",
    "configuration_blocked": (
        "The JD browser fallback is not enabled. Enable it in your own environment first; "
        "no other automated entry is tried. No prices are shown."
    ),
}


def jd_browser_scope(request: ShoppingRequest, message: str) -> dict:
    return {"request": request.model_dump(mode="json"), "message": (message or "")[:200]}


def jd_browser_fallback_needed(settings: Settings, request: ShoppingRequest) -> bool:
    """Whether the official JD entry is blocked for this live JD_CN request."""
    if settings.data_mode != "live" or request.market != "JD_CN":
        return False
    return bool(settings.for_market(request.market).data_blockers())


def _build_adapter(settings: Settings):
    from worthpilot.jd_browser import ChromeProfileDriver, JdBrowserAdapter

    config = settings.jd_browser_config()
    return JdBrowserAdapter(config, ChromeProfileDriver(config))


def _scope_request(scope: dict) -> ShoppingRequest | None:
    if not isinstance(scope, dict):
        return None
    raw = scope.get("request")
    if not isinstance(raw, dict):
        return None
    try:
        return ShoppingRequest.model_validate(raw)
    except ValidationError:
        return None


def _outcome(
    status: str,
    *,
    reason: str | None = None,
    query: str | None = None,
    items: list | None = None,
    login_window_opened: bool = False,
) -> dict:
    return {
        "status": status,
        "reason": reason,
        "query": query,
        "items": items or [],
        "login_window_opened": login_window_opened,
    }


def run_jd_browser_search(settings: Settings, scope: dict) -> dict:
    """Run the consent-approved JD browser fallback and return a plain outcome."""
    request = _scope_request(scope)
    if request is None or request.market != "JD_CN":
        return _outcome("failed", reason="invalid_scope")
    if settings.data_mode == "demo":
        return _outcome("blocked", reason="demo")
    if settings.jd_browser_blockers():
        return _outcome("blocked", reason="configuration_blocked")
    keyword = search_term(get_contract(request.category), request.market)
    try:
        adapter = _build_adapter(settings)
    except Exception:
        return _outcome("failed", reason="unexpected_error", query=keyword)
    try:
        identifiers = adapter.search(request)
        query = getattr(adapter, "last_query", None) or keyword
        items = [adapter.details(identifier).model_dump(mode="json") for identifier in identifiers]
    except SourceError as error:
        query = getattr(adapter, "last_query", None) or keyword
        if error.code == "login_required":
            opened = False
            try:
                opened = bool(adapter.open_login_window())
            except SourceError:
                opened = False
            return _outcome(
                "login_required",
                reason=error.code,
                query=query,
                login_window_opened=opened,
            )
        if error.code == "captcha_or_risk_control":
            return _outcome("risk_control", reason=error.code, query=query)
        if error.code == "rate_limited":
            return _outcome("rate_limited", reason=error.code, query=query)
        return _outcome("failed", reason=error.code, query=query)
    except Exception:
        return _outcome("failed", reason="unexpected_error", query=keyword)
    return _outcome("collected" if items else "empty", query=query, items=items)


def jd_browser_attempted(outcome: dict) -> bool:
    """Whether the consent was used for an actual browser read attempt."""
    if outcome.get("status") == "blocked":
        return False
    if outcome.get("status") == "failed" and outcome.get("reason") == "invalid_scope":
        return False
    return True


def _price_text(value: object) -> str:
    try:
        return str(Decimal(str(value)).quantize(Decimal("0.01")))
    except (InvalidOperation, ValueError):
        return str(value)


def jd_browser_reply(outcome: dict) -> str:
    status = outcome.get("status")
    reason = str(outcome.get("reason") or "unknown")
    if status == "blocked":
        return BLOCKED_REPLIES.get(
            reason, "The JD browser fallback is blocked (" + reason + "). No prices are shown."
        )
    if status == "login_required":
        if outcome.get("login_window_opened"):
            return (
                "JD needs sign-in before the search page can be read. A dedicated browser "
                "window was opened for you; sign in there yourself (WorthPilot never "
                "handles your password or scans codes). After signing in, reply yes to "
                "continue, or no to stop. No prices are shown yet."
            )
        return (
            "JD needs sign-in, but the dedicated browser window could not be opened. Check "
            "the browser installation in your own environment, then reply yes to try again "
            "or no to stop. No prices are shown yet."
        )
    if status == "risk_control":
        return (
            "JD showed a verification or risk-control page. Automation stopped, nothing was "
            "retried, and WorthPilot never bypasses captcha or risk control. Try again "
            "later. No prices are shown."
        )
    if status == "rate_limited":
        return (
            "The JD browser fallback is pausing after a verification page. Try again later. "
            "No prices are shown."
        )
    if status == "empty":
        return "No JD search page items were found for this query. No prices are shown."
    if status == "failed":
        return "The JD browser fallback failed (" + reason + "). No prices are shown."
    lines = ["JD search page display prices (not coupon or final prices):"]
    for index, item in enumerate(outcome.get("items") or [], 1):
        offer = item.get("offer") or {}
        currency = offer.get("currency", "CNY")
        lines.append(str(index) + ". " + str(item.get("title") or "Unnamed item"))
        lines.append("   Display price: " + currency + " " + _price_text(offer.get("price")))
        lines.append("   Representative link: " + str(offer.get("url") or ""))
    lines.append(
        "Only search page display prices are shown; coupon, PLUS and checkout prices are "
        "not included, and specifications are not verified from the search page."
    )
    return "\n".join(lines)


def complete_jd_browser_consent(repository, settings: Settings, consent: dict) -> dict:
    """Execute a granted ``jd_browser_access`` consent and return updated turn fields.

    A sign-in page keeps the consent granted but unexecuted so the user can sign in in
    the dedicated window and reply yes again to resume; nothing is retried automatically.
    """
    outcome = run_jd_browser_search(settings, consent.get("scope") or {})
    if jd_browser_attempted(outcome) and outcome.get("status") != "login_required":
        repository.mark_consent_executed(consent["id"])
        consent = repository.consent(consent["id"])
    return {"consent": consent, "jd_browser": outcome, "reply": jd_browser_reply(outcome)}


def granted_jd_browser_consent(repository, session_id: str) -> dict | None:
    """Return the newest JD browser consent when it is granted but not yet executed."""
    for record in repository.consents(session_id):
        if record.get("type") != "jd_browser_access":
            continue
        if record.get("status") == "granted" and record.get("executed_at") is None:
            return record
        return None
    return None


__all__ = [
    "BLOCKED_REPLIES",
    "JD_BROWSER_DENY_REPLY",
    "JD_BROWSER_PROMPT",
    "JD_BROWSER_STOPPED_REPLY",
    "complete_jd_browser_consent",
    "granted_jd_browser_consent",
    "jd_browser_attempted",
    "jd_browser_fallback_needed",
    "jd_browser_reply",
    "jd_browser_scope",
    "run_jd_browser_search",
]
