"""Consent records and consent-reply rules.

A consent request must explain why it is needed, what will happen, and whether sign-in
is involved. A reply only applies to the current pending action. Ambiguous replies are
never treated as consent. A granted consent can be revoked before it is executed.
"""

from __future__ import annotations

import re
from typing import Literal

from worthpilot.intake import lexicon

ConsentType = Literal["xhs_research", "continue_product_search", "price_watch", "jd_browser_access"]
ConsentStatus = Literal["pending", "granted", "denied", "revoked"]
ReplyDecision = Literal["allow", "deny", "ambiguous"]

EXPLANATION_VERSION = "2026-12-26"

EXPLANATIONS: dict[str, str] = {
    "xhs_research": (
        "Why: public Xiaohongshu notes can show how a product category is used in "
        "practice before checking prices. What happens: WorthPilot asks your local "
        "Xiaohongshu MCP service for public notes using your approved category or "
        "use-case terms and quotes short excerpts with real post links. Sign-in: uses "
        "the already signed-in local MCP service; WorthPilot never signs in, scans QR "
        "codes, reads another project's credentials or bypasses login, captcha or "
        "platform risk control."
    ),
    "continue_product_search": (
        "Why: product listings are needed to compare prices against your constraints. "
        "What happens: WorthPilot queries the selected market once and records price, "
        "source and collection time. Sign-in: not needed for the configured source."
    ),
    "price_watch": (
        "Why: a saved watch can alert you when the price reaches your target. "
        "What happens: WorthPilot rechecks the price on a schedule and sends a "
        "notification. Sign-in: not needed; no purchase is made."
    ),
    "jd_browser_access": (
        "Why: the official JD API entry is not configured, and the JD fallback can read "
        "search page display prices so you can compare them. What happens: WorthPilot "
        "opens a dedicated browser profile (not your everyday browser) for JD mainland "
        "pages only, and reads the search page display price of listed items at a "
        "low-frequency, read-only pace; that display price is not coupon or final price. "
        "Sign-in: you may need to sign in yourself in the dedicated browser window; "
        "WorthPilot never signs in, never handles your password or scans codes, and "
        "never bypasses login, captcha or platform risk control. If you decline, no "
        "browser is used and no other automated entry is tried."
    ),
}

CONSENT_TYPES = tuple(EXPLANATIONS)

_PUNCTUATION = re.compile(r"[\s，。！？、,.!?~～…:：;；\"'“”‘’（）()]+")


def explanation_for(consent_type: str) -> tuple[str, str]:
    """Return the user-facing explanation and its version for a consent type."""
    if consent_type not in EXPLANATIONS:
        raise ValueError(f"Unknown consent type '{consent_type}'")
    return EXPLANATIONS[consent_type], EXPLANATION_VERSION


def _contains(text: str, term: str) -> bool:
    term = term.lower()
    if term.isascii() and re.fullmatch(r"[a-z0-9 ]+", term):
        pattern = rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])"
        return re.search(pattern, text) is not None
    return term in text


def parse_consent_reply(message: str) -> ReplyDecision:
    """Classify a reply as allow, deny or ambiguous.

    Deny is evaluated first because negation phrases contain allow words
    (for example, a denial phrase may contain the word for "allowed").
    """
    text = message.strip().lower()
    compact = _PUNCTUATION.sub("", text)
    if not compact:
        return "ambiguous"
    words = lexicon()
    if any(_contains(text, term) for term in words["consent_deny_terms"]):
        return "deny"
    if any(_contains(text, term) for term in words["consent_allow_terms"]):
        return "allow"
    return "ambiguous"


def response_text(decision: str) -> str:
    if decision == "allow":
        return "Consent recorded for this action only."
    if decision == "deny":
        return "Consent declined. Nothing will be executed for this action."
    return "I could not tell whether you allow this. Please answer yes or no."


def decide_from_reply(
    repository, session_id: str, message: str
) -> tuple[ReplyDecision, dict | None]:
    """Apply a user's reply to the current pending consent of a session.

    Ambiguous replies leave the consent pending and are never treated as consent.
    When no consent is pending the reply is reported as ambiguous with no record.
    """
    pending = repository.pending_consent(session_id)
    if pending is None:
        return "ambiguous", None
    decision = parse_consent_reply(message)
    if decision == "ambiguous":
        return decision, pending
    record = repository.decide_consent(
        pending["id"], decision == "allow", source="reply", choice=decision
    )
    return decision, record


def require_granted(repository, consent_id: str, consent_type: str) -> dict:
    """Return the consent when it is granted for the expected type, otherwise raise."""
    record = repository.consent(consent_id)
    if record["type"] != consent_type:
        raise ValueError("Consent type does not match the pending action")
    if record["status"] != "granted":
        raise ValueError("Consent is not granted for this action")
    return record


__all__ = [
    "CONSENT_TYPES",
    "EXPLANATIONS",
    "EXPLANATION_VERSION",
    "ConsentStatus",
    "ConsentType",
    "ReplyDecision",
    "decide_from_reply",
    "explanation_for",
    "parse_consent_reply",
    "require_granted",
    "response_text",
]
