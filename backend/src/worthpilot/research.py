"""Consent-gated Xiaohongshu public-note research (PRD F3).

Runs only after the user explicitly grants the ``xhs_research`` consent. It checks the
local Xiaohongshu MCP service and its sign-in state through the read-only adapter,
searches public notes by the user's category and use-case terms, and returns only notes
that have a real post link. It never scans QR codes, never reads another project's
credentials, never bypasses login, captcha or platform risk control, and never jumps from
research to JD sign-in. Model mentions without a linked post are not shown.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import httpx

from worthpilot.adapters import SourceError
from worthpilot.intake import _matches, lexicon
from worthpilot.xiaohongshu import XiaohongshuAdapter

if TYPE_CHECKING:
    from worthpilot.config import Settings

BLOCKED_CODES = frozenset(
    {
        "not_configured",
        "access_not_approved",
        "storage_not_approved",
        "login_required",
        "authorization_denied",
    }
)
ATTEMPTED_BLOCKED_CODES = frozenset({"login_required", "authorization_denied"})

BLOCKED_REPLIES: dict[str, str] = {
    "demo": "Demo mode does not query live Xiaohongshu notes.",
    "not_configured": (
        "The local Xiaohongshu MCP service is not configured. Configure it in your own "
        "environment first; WorthPilot will not use another automated entry."
    ),
    "access_not_approved": (
        "Access to public Xiaohongshu content is not confirmed, so no notes were read."
    ),
    "storage_not_approved": (
        "Permission to store short excerpts is not confirmed, so no notes were read."
    ),
    "login_required": (
        "The local Xiaohongshu MCP service is not signed in. Sign in there yourself, then "
        "ask again; WorthPilot does not scan QR codes, read other projects' credentials or "
        "bypass login, captcha or platform risk control."
    ),
    "authorization_denied": (
        "The local Xiaohongshu MCP service denied access. Check your own service "
        "authorization; WorthPilot will not bypass it."
    ),
}


def research_terms_from_message(message: str) -> list[str]:
    """Pick the bounded category/use-case terms that appear in a user message."""
    text = (message or "").strip().lower()
    if not text:
        return []
    candidates = [term for term in lexicon()["research_match_terms"] if _matches(text, term)]
    candidates.sort(key=len, reverse=True)
    chosen: list[str] = []
    for term in candidates:
        if any(term.casefold() in existing.casefold() for existing in chosen):
            continue
        chosen.append(term)
    return chosen[:6]


def _scope_terms(scope: dict) -> list[str]:
    raw = scope.get("terms") if isinstance(scope, dict) else None
    if not isinstance(raw, list):
        return []
    allowed = {term.casefold() for term in lexicon()["research_match_terms"]}
    terms: list[str] = []
    for value in raw:
        if not isinstance(value, str):
            continue
        term = value.strip()
        if 2 <= len(term) <= 80 and term.casefold() in allowed and term not in terms:
            terms.append(term)
    return terms[:6]


def _run_async(coroutine):
    """Run an async read from synchronous chat/API code, even inside a running loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()


async def _collect(settings: Settings, query: str, terms: list[str]) -> list:
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        adapter = XiaohongshuAdapter(settings.xhs_config(), client)
        return await adapter.research(query, terms)


def run_research(settings: Settings, scope: dict) -> dict:
    """Run the consent-approved public-note research and return a plain outcome."""
    terms = _scope_terms(scope)
    if not terms:
        return {
            "status": "needs_terms",
            "terms": [],
            "query": None,
            "notes": [],
            "reason": None,
        }
    query = " ".join(terms)
    if settings.data_mode == "demo":
        return {
            "status": "blocked",
            "terms": terms,
            "query": query,
            "notes": [],
            "reason": "demo",
        }
    reasons = settings.experience_blockers()
    if reasons:
        return {
            "status": "blocked",
            "terms": terms,
            "query": query,
            "notes": [],
            "reason": "configuration_blocked",
        }
    try:
        notes = _run_async(_collect(settings, query, terms))
    except SourceError as error:
        status = "blocked" if error.code in BLOCKED_CODES else "failed"
        return {
            "status": status,
            "terms": terms,
            "query": query,
            "notes": [],
            "reason": error.code,
        }
    except Exception:
        return {
            "status": "failed",
            "terms": terms,
            "query": query,
            "notes": [],
            "reason": "unexpected_error",
        }
    return {
        "status": "collected" if notes else "empty",
        "terms": terms,
        "query": query,
        "notes": [note.model_dump(mode="json") for note in notes],
        "reason": None,
    }


def research_attempted(outcome: dict) -> bool:
    """Whether the consent was used for an actual external read attempt."""
    if outcome.get("status") in {"collected", "empty", "failed"}:
        return True
    return outcome.get("status") == "blocked" and outcome.get("reason") in ATTEMPTED_BLOCKED_CODES


def research_reply(outcome: dict) -> str:
    status = outcome.get("status")
    if status == "needs_terms":
        return (
            "Which product category or use case should I research? For example: laptop, "
            "gaming, battery life, study or office work. No search has been sent yet."
        )
    if status in {"blocked", "failed"}:
        reason = str(outcome.get("reason") or "unknown")
        if status == "blocked":
            prefix = BLOCKED_REPLIES.get(
                reason, "Xiaohongshu research is blocked (" + reason + ")."
            )
        else:
            prefix = (
                "Xiaohongshu research failed (" + reason + "); no notes are fabricated and "
                "no price lookup was started."
            )
        return prefix + " No notes are shown."
    terms = ", ".join(outcome.get("terms") or [])
    if status == "empty":
        return (
            "No public Xiaohongshu notes matched this sample for: "
            + terms
            + ". This does not mean the product is risk-free. "
            "Would you like me to query product prices instead?"
        )
    lines = [
        "Public Xiaohongshu posts from this sample (subjective, unverified, not specifications):"
    ]
    for index, note in enumerate(outcome.get("notes") or [], 1):
        matched = ", ".join(note.get("matched_terms") or [])
        topics = ", ".join(note.get("mentioned_topics") or [])
        lines.append(str(index) + ". " + note["title"])
        detail = "   Matched: " + matched
        if topics:
            detail += "; mentioned topics: " + topics
        lines.append(detail)
        lines.append("   Excerpt: " + note["excerpt"])
        lines.append("   Representative post: " + note["source_url"])
    lines.append("Mentions only reflect this small sample, not sales or site-wide ranking.")
    lines.append("Would you like me to query product prices next?")
    return "\n".join(lines)


def complete_research_consent(repository, settings: Settings, consent: dict) -> dict:
    """Execute a granted ``xhs_research`` consent and return updated turn fields."""
    outcome = run_research(settings, consent.get("scope") or {})
    if research_attempted(outcome):
        repository.mark_consent_executed(consent["id"])
        consent = repository.consent(consent["id"])
    return {"consent": consent, "research": outcome, "reply": research_reply(outcome)}


__all__ = [
    "complete_research_consent",
    "research_attempted",
    "research_reply",
    "research_terms_from_message",
    "run_research",
]
