# Xiaohongshu public-experience supplement: read-only MCP integration boundary

Check date: 2026-12-23. **What was completed is source review, adapter, and offline contract tests, not a successful real Xiaohongshu login integration.**

This module does not replace any product quote source, nor write facts into product spec verification. It only returns very short excerpts from users' public notes as subjective experience and risk clues to verify. Even if a note contains numbers for price, RAM, or battery life, they cannot become quotes, concrete SKU parameters, basis for passing hard conditions, or confirmed risks.

## 1. First-hand references checked

- Official platform robots: <https://www.xiaohongshu.com/robots.txt>. The `User-agent: *` section read this time is `Disallow: /`. Public web pages being visible, an account being logged in, or a third-party MCP being runnable cannot be understood as permission for automated collection. This app does not scrape the platform pages directly, nor can a third-party service be used to bypass access controls.
- Official open platform: <https://open.xiaohongshu.com/>. This is the official entry, **not the MCP endpoint this adapter uses**; no official authorization commitment for public-note MCP was obtained from that page.
- Official agreement entry: <https://agree.xiaohongshu.com/h5/terms/ZXXY20220331001/-1>. Only a dynamic page shell was obtained this time, not a fully reviewable agreement text, so no claim of completed platform-agreement or note-storage rights review.
- Official MCP Streamable HTTP spec: <https://modelcontextprotocol.io/specification/2025-06-18/basic/transports>. The adapter performs initialize, initialized notification, tool catalog check, and JSON-RPC tool calls; handles JSON and bounded SSE responses, carrying the negotiated protocol version and server session header.
- Third-party maintained project: <https://github.com/xpzouying/xiaohongshu-mcp>. **Not official Xiaohongshu MCP, not an official shopping API.** Confirmed via `git ls-remote` and read source at revision: `7f0fe84a319b66d4226d9a71373406b663ffe67c`. Did not install, start, or execute the project.

Specific sources:

- [Tool names and input structure](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/mcp_server.go)
- [Login, search, detail result wrapping](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/mcp_handlers.go)
- [HTTP MCP routes](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/routes.go)
- [Service auth](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/middleware.go)
- [Note search and detail fields](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/xiaohongshu/types.go)
- [Service-layer search return](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/service.go)
- [Detail outermost return](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/types.go)

So the application methods intentionally differ from real remote tool names:

| App method | Remote tool and params | Result read |
| --- | --- | --- |
| `check_login_status()` | `check_login_status`, `{}` | One text content block, strictly recognizing first line `✅ 已登录` or `❌ 未登录` |
| `search_notes(query, approved_terms)` | `search_feeds`, `{"keyword": query}` | `feeds[].id / xsecToken / modelType / noteCard.displayTitle` in JSON text |
| `get_note_detail(note_id, approved_terms)` | `get_feed_detail`, `{"feed_id": note_id, "xsec_token": ephemeral_token, "load_all_comments": false}` | `feed_id / data.note.noteId / title / desc` in JSON text |

The adapter never sends the fictional remote names `search_notes` or `get_note_detail` to the service. If deployed tool names, param structure, login text, or response structure change, it reports a protocol error explicitly rather than guessing another interface.

## 2. Main-task wiring

Separate config and evidence definitions in `backend/src/worthpilot/xiaohongshu.py`; no need to modify global Settings or domain. The main task can map results to a separate `ExperienceNote`; do not let domain import this adapter back, to avoid a circular import with existing adapters.

```python
from worthpilot.xiaohongshu import XhsConfig, XiaohongshuAdapter

if request.include_experiences:
    adapter = XiaohongshuAdapter(
        XhsConfig(
            enabled=settings.allow_xhs_calls,
            mcp_url=settings.xhs_mcp_url,
            auth_token=settings.xhs_mcp_token,
            access_approved=settings.xhs_access_approved,
            storage_approved=settings.xhs_storage_approved,
        ),
        client,
    )
    notes = await adapter.collect(
        query="ThinkPad X1 Carbon Gen 12 体验",
        approved_terms=["ThinkPad", "X1 Carbon Gen 12"],
    )
```

The brand/model here only demonstrates call syntax, **not a query record that returned real notes**. The actual query is constructed by the main task from acquired product identity info; when identity is insufficient, skip the supplement rather than letting the model pick broad terms to pretend a match.

- When `include_experiences=False`, do not call the adapter, including login check; unselected means no HTTP at all.
- Client must be passed by the caller. The adapter does not create or close clients, does not call the model gateway, and does not auto-retry.
- Use a dedicated `httpx.AsyncClient`, suggest `trust_env=False`, `follow_redirects=False`, transport retries 0. The main task reserves the shared tool budget via that client's async request hook; initialize and notifications pass through the same hook. Do not log request bodies, auth headers, session headers, or raw remote responses in the hook.
- Create a new adapter per run; rebuilding an instance cannot reset the main task's persisted total budget. The same instance rejects concurrent operations, avoiding token-reference cross-contamination.
- `auth_token` is an optional Bearer token for the user's own MCP service, not a platform cookie; default empty, not included when serializing config. Empty URL and disabled both explicitly block.
- Accept only explicit `/mcp` URLs; remote must be HTTPS, HTTP only for loopback. Forbid embedded auth, query tokens, fragments, and redirects.
- `access_approved` and `storage_approved` must be separately confirmed by the user, default false. These local flags **are not** platform-granted access or storage permission; keep off until real authorization checks are done.

### Config and caps

| Field | Default | Boundary |
| --- | --- | --- |
| `enabled` | `False` | Enable only when explicitly chosen |
| `mcp_url` | `None` | `""` also treated as unconfigured |
| `access_approved` / `storage_approved` | `False` | missing either blocks before network |
| `auth_token` | empty `SecretStr` | optional user-owned MCP auth |
| `timeout_seconds` | 15 | wall-clock cap per actual HTTP, max 60 |
| `operation_timeout_seconds` | 60 | overall wall-clock cap per public method, max 120 |
| `max_http_requests` | 12 | instance-lifetime attempt cap, max 24; includes handshake, failures; not reset by clear |
| `max_notes` | 2 | hard cap 2 |
| `max_response_bytes` | 512000 | guard before and after single HTTP decoding, hard cap 1000000 |
| `max_excerpt_chars` | 240 | description excerpt hard cap 400 chars and at most half of cleaned body, short notes not copied whole; title separately capped at 120 |

A first `collect()` returning two notes normally needs at most **7 HTTP requests**: initialize, initialized notification, tools/list, login check, one search, two details. No suitable notes usually 5; not logged in stops after 4; unconfigured/missing permission 0. No paging, re-search, comment scrolling, media download, or auto-reconnect. `http_attempts` is a conservative attempt count; if the shared hook refuses to send, that local attempt still counts but cannot claim real network access occurred.

## 3. Output model and use

`collect(query: str, approved_terms: list[str] | tuple[str, ...]) -> list[PublicNoteEvidence]`, at most two items.

- Identification and traceability: `evidence_id`, `note_id`, `source_url`, UTC `observed_at`.
- Minimal excerpt: `title`, `excerpt`, `matched_terms`, `source_fields`, `mentioned_topics`.
- Fixed source semantics: `source_kind="xiaohongshu_public_note"`, `evidence_kind="subjective_experience"`, `trust="unverified_author_claim"`, `match_basis="explicit_terms_only"`.
- Fixed constraints: `content_is_untrusted=True`, `usable_for_constraints=False`, `product_identity_verified=False`.
- No price, currency, RAM, SSD, stock, SKU, or constraint-pass fields; the report must put it in the subjective-experience section, not merge into product-fact evidence or deterministic verification.

`approved_terms` at most six, must be confirmed by the caller, at least including a concrete model or generation number; brand-only or RAM-only is rejected. Both search titles and the finally stored title/excerpt must satisfy all terms, with strict English/number boundary matching, e.g. Gen 12 does not match Gen 120/12s. The algorithm is deliberately conservative: notes omitting the model, model beyond the short excerpt, or only generic-brand content may be dropped.

Even if all terms appear, that **does not prove the note discusses the same config or SKU**, let alone that the author really used the product. `mentioned_topics` only means words like "battery / heat / noise / after-sales / lag / failure" appear; it is not sentiment judgment or proof a risk exists; "no heat" is still only tagged as mentioning heat.

The source URL only contains the canonical note ID, no access token. This clean link may require the user to log in or search in the platform; anonymous click-through is not guaranteed, and `xsec_token` must not be put back in the link to improve accessibility.

## 4. Security, retention, and blockers

- Allowlist only `check_login_status / search_feeds / get_feed_detail`. Never calls QR scan, write note, comment, like, favorite, profile, notification, cookie management, etc.
- `load_all_comments=False` is the source-verified default detail mode; the service may still include the first batch of comments. The adapter does not scroll/expand comments, drops all comment fields immediately, does not store, forward to model, or UI. The checked interface has no separate "return no comments at all" param; do not invent that capability.
- `xsec_token` is kept only as a SecretStr reference in adapter memory, at most two, expiring in 120 s; only the same search ID can read detail, single-use, cleared on collect completion, error, or cancel. Adapter internal state must not enter LangGraph checkpoint, tool events, or logs.
- Output is built by field allowlist. Does not copy author identity, avatar, IP region, engagement counts, comments, media links, raw responses; known tokens, external links, emails, obvious phone numbers, and sensitive assignment fields in the description are redacted. Not a perfect anonymization guarantee for arbitrary natural-language personal info.
- Does not auto-write files, database, or cache. If the caller stores short excerpts, it needs real storage permission, task-aligned access control, delete/expiry mechanisms; product-price cache policy cannot be borrowed. When permission is unconfirmed, only report blocking.
- JSON depth, single-page item count, tool count, HTTP size, and total wall time all capped. Errors expose only safe categories, no raw upstream error text echoed. No silent switch to fixture or demo.
- `health()` does not go online, gives status, login state, blocker code, attempt count, and capability limits. `check_login_status()` goes online and returns only bool; after not-logged-in, `collect()` raises `SourceError("login_required", ...)`, does not trigger any login flow.
- Common blocker codes: `not_configured`, `access_not_approved`, `storage_not_approved`, `login_required`, `authorization_denied`; failure codes also `rate_limited`, `budget_exhausted`, `timeout`, `source_error`, `protocol_error`, `parse_error`.
- An empty list only means this search found no usable excerpt satisfying the conservative match, not "this product has no risks". HTTP, login, protocol errors must appear in the report as supplement-source failure/blocker, not converted into "no negative reviews".

## 5. Verification and unresolved prerequisites

Contract tests:

```bash
backend/.venv/bin/pytest -q backend/tests/test_xiaohongshu.py
backend/.venv/bin/ruff check backend/src/worthpilot/xiaohongshu.py backend/tests/test_xiaohongshu.py
```

Tests use `httpx.MockTransport` and self-constructed data, covering JSON-RPC, session, JSON/SSE, tool catalog, login text, search/detail wrapping as specified by the real source; also check shared request hook, both caps, matching, redaction, HTTP errors, timeout, budget, forbidden tools, and errors not falling back. **These are offline contract results, not platform integration records.**

Current external blockers: no user-controlled MCP service URL, logged-in session, or actual platform access/storage permission provided or verified for this subtask; this task did not read any cookie from other projects, did not request QR code, start third-party service, or consume any model call. So cannot claim real notes fetched, Xiaohongshu production source connected, or end-to-end acceptance for that source. Later only bounded read-only acceptance after the user explicitly provides a compliant service and permission, honestly recording request count and obtained note IDs, rather than reinstalling unknown services and hoping.

## 6. 2026-12-26: F3 local Xiaohongshu MCP consent-based research (implemented, not live-verified)

Status: **implemented**, offline tests only; no real local Xiaohongshu MCP service running on this machine, no real login state or real note read record. The PRD forbids bypassing login, captcha, and platform risk control; this implementation complies.

Flow:

1. When the user expresses research intent (e.g. "check Xiaohongshu user experiences"), first issue an `xhs_research` consent request explaining Why / What happens / Sign-in (uses local logged-in MCP service, read-only public notes, no logging in on behalf, no QR scanning, no reading other projects' credentials, no bypassing login/captcha/risk control). No MCP connection before consent.
2. After consent, `worthpilot.research` executes: constructs the query from category/purpose words hit in the user message within the consent scope (lexicon `research_match_terms`, at most 6), calls the existing read-only adapter `XiaohongshuAdapter.research(query, terms)`, returns at most 2 notes with real post links.
3. The reply shows only title, matched terms, mentioned topics, short excerpt, and real post link, and explicitly says "subjective, unverified, not specs", not entering price/spec hard conditions; also asks whether to continue checking prices.
4. No matching terms returns `needs_terms`, asking the user for category or purpose, no search sent; Demo mode, unconfigured, unconfirmed access/storage permission, not logged in, or consent denied returns a blocker explanation, does not fabricate notes, does not jump to JD login.
5. The consent record is marked `executed_at` after execution; execution failure or blocking handled by existing rules.

Modules: `worthpilot.research` (`run_research`, `research_reply`, `research_attempted`, `complete_research_consent`, `research_terms_from_message`). Both chat and API consent-reply are wired.

Offline verification: `backend/tests/test_research.py` (fake adapter, no network). Does not prove real MCP service availability, login, or real return structure; deployment version changes are explicitly reported, no guessing interfaces.
