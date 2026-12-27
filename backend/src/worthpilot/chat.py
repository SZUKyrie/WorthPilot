"""Chat orchestrator: natural-language messages through the deterministic layers.

One endpoint accepts a user message and routes it:
- pending consent replies -> consent decision (ambiguous replies stay pending);
- a run waiting for input -> clarification answer or authorization confirmation;
- greetings / thanks / references to shown candidates -> deterministic replies;
- shopping intent -> intake draft, one question per turn, then a submitted run;
- research intent -> a consent request before any external read;
- durable facts -> long-term memory candidates (never budgets or one-off requests).

No model output is needed to route a message, and no fabricated facts are added:
replies either quote stored report data or state what the user can do next.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from worthpilot.consent import (
    decide_from_reply as decide_consent_reply,
)
from worthpilot.consent import (
    parse_consent_reply,
)
from worthpilot.consent import (
    response_text as consent_response_text,
)
from worthpilot.constraints import extract_constraints
from worthpilot.intake import (
    QUESTIONS,
    RequestDraft,
    classify_intent,
    classify_reference,
    default_reply,
    greeting_reply,
    is_ambiguous_reference,
    merge,
    next_question_key,
    resolve_reference,
    thanks_reply,
    to_request,
)
from worthpilot.jd_fallback import (
    JD_BROWSER_DENY_REPLY,
    JD_BROWSER_PROMPT,
    JD_BROWSER_STOPPED_REPLY,
    complete_jd_browser_consent,
    granted_jd_browser_consent,
    jd_browser_fallback_needed,
    jd_browser_scope,
)
from worthpilot.research import complete_research_consent, research_terms_from_message

if TYPE_CHECKING:
    from worthpilot.config import Settings
    from worthpilot.memory import MemoryStore
    from worthpilot.persistence import Repository

MAX_MESSAGE_LENGTH = 2000

WATCH_REPLY = (
    "To watch a price, open the watch panel with the product link, market, currency and "
    "your target price. I will recheck it on a schedule and notify you when it is reached."
)
TIMING_REPLY = (
    "Share the product link or finish a comparison first. Then I can compare the current "
    "price with recorded price history before you decide."
)
COMPARE_REPLY = (
    "Tell me which two options you want to compare, or ask me to search first so I can put "
    "candidates side by side with traceable evidence."
)
RESEARCH_PROMPT = "Would you like me to search public Xiaohongshu notes for this product?"
RUN_STARTED_REPLY = (
    "I saved your requirements and started a traceable search. I will share candidate "
    "cards with sources when the run finishes."
)
RUN_CONTINUE_REPLY = "Thanks, I am continuing the same run with your answer."
CONFIRM_AUTH_PROMPT = (
    "This run is waiting for you to confirm the source authorization. Reply yes to confirm "
    "or no to stop."
)
AMBIGUOUS_REFERENCE_REPLY = (
    "I cannot tell which candidate you mean. Say the first or second one, or the full title."
)


def _chat_key(run_id: str, message: str) -> str:
    digest = hashlib.sha256(f"{run_id}:{message}".encode()).hexdigest()[:24]
    return f"chat-{digest}"


def _submit_key(revision: int, message: str) -> str:
    digest = hashlib.sha256(message.encode()).hexdigest()[:24]
    return f"chat-{revision}-{digest}"


def _candidate_reply(report: dict, candidate_id: str) -> str:
    for comparison in report.get("comparisons", []):
        candidate = comparison.get("candidate", {})
        if candidate.get("candidate_id") != candidate_id:
            continue
        offer = candidate.get("offer", {})
        title = candidate.get("title") or "Unnamed candidate"
        return (
            f"{title}: {offer.get('currency', '')} {offer.get('price', '')} "
            f"from {offer.get('source', 'unknown source')}. "
            f"Status: {comparison.get('status', 'unknown')}."
        )
    return "That candidate is no longer part of the latest report. Ask for a new search."


def _handle_waiting_run(repository, run: dict, message: str) -> dict | None:
    if run.get("status") != "waiting_for_input":
        return None
    error = run.get("error") or {}
    code = error.get("code")
    if code == "clarification_required":
        updated = repository.act(
            run["id"], _chat_key(run["id"], message), "clarification_answered", message
        )
        return {
            "kind": "run_action",
            "reply": RUN_CONTINUE_REPLY,
            "run": updated,
        }
    if code == "user_action_required":
        decision = parse_consent_reply(message)
        if decision == "allow":
            updated = repository.act(
                run["id"],
                _chat_key(run["id"], "authorization_confirmed"),
                "authorization_confirmed",
            )
            return {"kind": "run_action", "reply": RUN_CONTINUE_REPLY, "run": updated}
        if decision == "deny":
            return {
                "kind": "reply",
                "reply": "Understood. This run stays paused and no source call is made.",
            }
        return {"kind": "reply", "reply": CONFIRM_AUTH_PROMPT}
    return None


def _handle_shopping(repository, settings: Settings, session: dict, message: str) -> dict:
    session_id = session["id"]
    saved = repository.draft(session_id)
    draft = RequestDraft.model_validate(saved["draft"]) if saved else None
    awaiting = saved["awaiting"] if saved else None
    fields, constraint_source = extract_constraints(settings, message, awaiting=awaiting)
    merged = merge(draft, message, awaiting=awaiting, extracted=fields)
    key = next_question_key(merged)
    if key is not None:
        repository.save_draft(session_id, merged.model_dump(mode="json"), key)
        return {
            "kind": "question",
            "reply": QUESTIONS[key],
            "awaiting": key,
            "draft": merged.model_dump(mode="json"),
            "constraint_source": constraint_source,
        }
    try:
        request = to_request(merged)
    except ValueError as error:
        repository.save_draft(session_id, merged.model_dump(mode="json"), None)
        return {
            "kind": "question",
            "reply": str(error),
            "awaiting": None,
            "constraint_source": constraint_source,
        }
    payload = request.model_dump(mode="json")
    for run in session.get("runs", []):
        if run.get("request") == payload and run.get("status") in {
            "queued",
            "running",
            "waiting_for_input",
            "succeeded",
        }:
            repository.clear_draft(session_id)
            return {
                "kind": "run_created",
                "reply": RUN_STARTED_REPLY,
                "run": run,
                "duplicate": True,
                "constraint_source": constraint_source,
            }
    if jd_browser_fallback_needed(settings, request):
        stale = granted_jd_browser_consent(repository, session_id)
        if stale is not None:
            repository.revoke_consent(stale["id"])
        consent = repository.request_consent(
            session_id, "jd_browser_access", jd_browser_scope(request, message)
        )
        repository.clear_draft(session_id)
        return {
            "kind": "consent_requested",
            "reply": f"{consent['explanation']} {JD_BROWSER_PROMPT} Please reply yes or no.",
            "consent": consent,
            "constraint_source": constraint_source,
        }
    revision = session["revision"]
    created = repository.submit(
        session_id,
        revision,
        request,
        _submit_key(revision, message),
        settings.data_mode,
        settings.model_mode,
        settings.demo_scenario,
        settings.for_market(request.market).blockers(),
        settings.agent_engine,
    )
    repository.clear_draft(session_id)
    reply = RUN_STARTED_REPLY
    if created["status"] == "blocked":
        reply = f"The run is blocked by configuration: {created['error']['message']}"
    elif created["status"] == "waiting_for_input":
        reply = "Please confirm: " + "; ".join(created["clarifications"])
    return {
        "kind": "run_created",
        "reply": reply,
        "run": created,
        "duplicate": False,
        "constraint_source": constraint_source,
    }


def _handle_research(repository, session_id: str, message: str) -> dict:
    consent = repository.request_consent(
        session_id,
        "xhs_research",
        {"message": message[:200], "terms": research_terms_from_message(message)},
    )
    return {
        "kind": "consent_requested",
        "reply": f"{consent['explanation']} {RESEARCH_PROMPT} Please reply yes or no.",
        "consent": consent,
    }


def handle_message(
    repository: Repository,
    settings: Settings,
    session_id: str,
    message: str,
    *,
    memory_store: MemoryStore | None = None,
) -> dict:
    """Route one chat message for a session and return the assistant turn."""
    text = (message or "").strip()
    if not text:
        raise ValueError("Message must not be empty")
    if len(text) > MAX_MESSAGE_LENGTH:
        raise ValueError(f"Message must be at most {MAX_MESSAGE_LENGTH} characters")
    session = repository.session(session_id)
    result: dict = {"session_id": session_id}

    if memory_store is not None:
        created = memory_store.remember_message(text)
        if created:
            result["memories_created"] = created
            suggestions = [row for row in created if row["status"] == "pending_confirmation"]
            if suggestions:
                result["memory_suggestions"] = suggestions

    pending = repository.pending_consent(session_id)
    if pending is not None:
        decision, consent = decide_consent_reply(repository, session_id, text)
        result.update(
            {
                "kind": "consent",
                "decision": decision,
                "consent": consent,
                "reply": consent_response_text(decision),
            }
        )
        if decision == "allow" and consent is not None and consent["type"] == "xhs_research":
            result.update(complete_research_consent(repository, settings, consent))
        elif decision == "allow" and consent is not None and consent["type"] == "jd_browser_access":
            result.update(complete_jd_browser_consent(repository, settings, consent))
        elif decision == "deny" and consent is not None and consent["type"] == "jd_browser_access":
            result["reply"] = JD_BROWSER_DENY_REPLY
        return result

    resume = granted_jd_browser_consent(repository, session_id)
    if resume is not None:
        decision = parse_consent_reply(text)
        if decision == "deny":
            record = repository.revoke_consent(resume["id"])
            result.update(
                {
                    "kind": "consent",
                    "decision": "deny",
                    "consent": record,
                    "reply": JD_BROWSER_STOPPED_REPLY,
                }
            )
            return result
        if decision == "allow":
            result.update({"kind": "consent", "decision": "allow", "consent": resume})
            result.update(complete_jd_browser_consent(repository, settings, resume))
            return result

    latest = session["runs"][0] if session.get("runs") else None
    if latest is not None:
        waiting = _handle_waiting_run(repository, latest, text)
        if waiting is not None:
            result.update(waiting)
            return result

    intent = classify_intent(text, has_context=bool(latest and latest.get("report")))
    if intent == "greeting":
        result.update({"kind": "reply", "reply": greeting_reply()})
        return result
    if intent == "thanks":
        result.update({"kind": "reply", "reply": thanks_reply()})
        return result

    if latest and (classify_reference(text) is not None or is_ambiguous_reference(text)):
        report = latest.get("report") or {}
        recommended = report.get("recommended_ids") or []
        if recommended:
            resolved = resolve_reference(text, recommended)
            if resolved is not None:
                result.update(
                    {
                        "kind": "reference",
                        "candidate_id": resolved,
                        "reply": _candidate_reply(report, resolved),
                    }
                )
                return result
            result.update({"kind": "reply", "reply": AMBIGUOUS_REFERENCE_REPLY})
            return result

    if intent == "shopping":
        result.update(_handle_shopping(repository, settings, session, text))
        return result
    if intent == "research":
        result.update(_handle_research(repository, session_id, text))
        return result
    if intent == "watch":
        result.update({"kind": "reply", "reply": WATCH_REPLY})
        return result
    if intent == "timing":
        result.update({"kind": "reply", "reply": TIMING_REPLY})
        return result
    if intent == "compare":
        result.update({"kind": "reply", "reply": COMPARE_REPLY})
        return result
    result.update({"kind": "reply", "reply": default_reply()})
    return result


__all__ = ["handle_message"]
