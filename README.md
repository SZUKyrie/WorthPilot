# WorthPilot

**A shopping research agent for products and merchandise—not a computer-only platform.** The interface is English and product-agnostic. Laptop research is the currently implemented category; other categories require their own data and validation support and are not presented as available. Original source text and historical records retain their original language.

An evidence-backed, constrained, traceable shopping decision workbench. The current default is **validated dynamic DAG + Ref + bounded concurrency + Reviewer / partial replanning + EvidenceStore + manageable cross-session preferences** — not wrapping a single model Q&A. Supports real accounts and data isolation, a memory center, price watches and notifications, shopping chat, authorization records, and data export/delete; local by default, never auto-shops.

The local `.env` selects **live product data + live model**. The new DAG actually ran on 2026-12-23: Wanqing generated an 8-node plan with Ref, Shop was called 8 times and returned 3 live evidence items; 2 model requests totaled 7,687 tokens. **This run did not fully pass**: some details failed, all 3 candidates had insufficient evidence, the model Reviewer stopped voluntarily with no recommendation, and only rule verification passed with no additional LLM audit. Strict acceptance passed 7 of 8 items; the receipt `.data/dag-live-acceptance/receipt.json` keeps the failed status. The historical action-loop receipt is stored separately at `.data/live-acceptance/receipt.json` and is not mixed into new-version acceptance. eBay, JD, and Xiaohongshu still have independent authorization blockers. See `docs/testing.md`.

## Implemented

- React / TypeScript / Ant Design English workbench: product-agnostic positioning that explicitly separates the currently supported laptop category from other not-yet-connected products; a result-first single-column UI, simplified request and advanced filters, collapsible workflow, separate mode labels, evidence, and version history.
- Five workspace pages: Research (default), Chat, Price watches, Memory, Account. Sidebar pages load on demand; unopened pages make no requests.
- Real accounts: register, login, logout, display name, device token (Bearer), and device revocation; each account's sessions, preferences, memories, authorizations, and watch tasks are fully isolated. With `WP_REQUIRE_AUTH=true`, anonymous requests always get 401. Passwords are stored only as hashes, tokens only as hashes, and never logged.
- Account and privacy: export personal data (`GET /account/export`), delete account (`DELETE /account`, cascading session, run, preference, memory, and watch task deletion), turn off long-term memory personalization (also clearing memories).
- Memory center: only long-term valuable information; users can view, search/recall, add, confirm pending items, edit, delete, and clear all. Inferred preferences are labelled with source and confidence, and important preferences go to a pending-confirmation state.
- Price watches and notifications: create a target price by source, product, and market/currency; pause/resume/cancel and change the target price; the worker checks periodically and produces notifications. `WP_WATCH_INTERVAL_SECONDS` controls the interval (default 60 s).
- Shopping chat: send messages in a session to get clarification questions, research tasks, or authorization requests; extract budget, purpose, minimum RAM/storage, condition, and brand conditions from messages into the draft (live model extraction, scripted rules as fallback, model failure falls back to rules); cancel runs, open the research view, view session history; failed sends can be retried with input restored.
- Xiaohongshu research (F3, basic version implemented, offline tests pass, not live-verified): only after user consent, via local Xiaohongshu MCP + logged-in state; read-only public notes, no logging in on the user's behalf, no QR scanning, no bypassing login/captcha/risk control, no reading other projects' credentials.
- JD browser fallback (F5, basic version implemented, offline tests pass, not live-verified): when the official JD API is not configured and the user explicitly consents, use a dedicated browser profile + JD login state to read search-page display prices (not post-coupon/final price, not the official JD API); low frequency, cache, serial, stop immediately on captcha/risk control; refusal stops it and uses no other automatic entry.
- Authorization records: view authorization requests per session, allow/deny/revoke; authorization decisions record source and time.
- Observability: request logs auto-redact (no keys, cookies, passwords, Authorization headers), counters, latency, and alert thresholds (`GET /metrics`, `/health` domain alerts), circuit breakers protect external dependencies.
- Comparison results show affiliate disclosure text (`affiliate_disclosure`).
- FastAPI API + separate worker; SQLite persisted queue, atomic claim, idempotent submit, revision checks, shared call counters.
- LangGraph manages plan / execute / review / publish; the model outputs a strict-Schema tool graph, and the server checks allowlist, params, dependencies, cycles, and Ref, with topological layers of at most 3-way concurrency.
- Persisted read-only steps are reused by scope, implementation version, params, dependency fingerprint, and validity; upstream changes invalidate descendants. Live source caching is off by default and needs separate source permission.
- At most 3 reviews, 2 replans; model default 4 calls, tools default 12, and actual external retries count too. Repeated failure, no progress, or authorization issues stop explicitly or wait for the user.
- EvidenceStore trims observations and marks external text; the final answer is model-audited, and on model failure/exhausted budget explicit deterministic verification is used — deterministic failure is never published.
- Users explicitly confirm saving, applying, and deleting cross-session soft preferences; separate SQLite by default, MySQL optional (not yet live-tested). Long-term memory is not inferred from purpose and does not override hard constraints. Long-term memory and preferences are stored separately; memories are not shared across accounts.
- Budget list price / all-in cost separated; unknown fees are not zeroed; concrete variants and conditions are not mixed. The model cannot fabricate prices, specs, links, or loosen conditions.
- Shop official anonymous read-only catalog adapter is live-verified; the eBay adapter still lacks tokens and is not live-verified. demo fixtures are used only when demo is explicitly selected.
- Basic cancel, late-publish prevention, SSE cursor catch-up. After a worker crash or restart, leftover running tasks are immediately re-queued and resumed from checkpoint without repeating completed steps or resetting budget; the same task auto-resumes at most 3 times, then repeated interruptions mark it failed (`worker_interrupted`). Worker task claiming and price-watch checks cover all accounts.

## Startup

Requires Node.js **22.12+**, a Python bootstrap environment, and network for package downloads. setup uses uv to manage project-local Python **3.12**; it does not buy services, apply for permissions, or create Git commits.

```bash
cd /Users/heyanhong/Develop/WorthPilot
bash scripts/setup.sh
```

Local dependencies are installed, live model calls are enabled, and the acceptance session is kept. The live Agent still needs the gateway-referenced credential present in the launch environment; API and worker config must match. Each new submission makes at most 4 model calls and does not auto-order. Use three terminals:

Before upgrading an existing database, confirm no active tasks, stop the project's API/worker, then run `backend/.venv/bin/python -m worthpilot.worker --migrate`. This machine has been migrated and restarted; old reports do not get fabricated DAG records.

```bash
bash scripts/dev.sh api       # 127.0.0.1:8000
bash scripts/dev.sh worker    # separate persisted task executor
bash scripts/dev.sh frontend  # 127.0.0.1:5173
```

Open `http://127.0.0.1:5173`, click "Try a demo request" → "Start research". Missing credentials or authorization clearly blocks with no fake recommendation. If "Waiting for worker" persists, check the second process. The health endpoint only checks API / database and does not fake a worker liveness probe.

Anonymous use is available by default (demo mode). To require login, set `WP_REQUIRE_AUTH=true` in the API and worker `.env`, then register an account in the sidebar Account page; subsequent requests need `Authorization: Bearer <token>`. Price-watch checks run in the worker at the `WP_WATCH_INTERVAL_SECONDS` interval (default 60 s). `GET /api/v1/metrics` returns counters, latency, and alerts.

## Verification

```bash
backend/.venv/bin/pytest -q backend/tests
backend/.venv/bin/ruff check backend
backend/.venv/bin/ruff format --check backend
npm --prefix frontend run test
npm --prefix frontend run build
PLAYWRIGHT_BROWSERS_PATH="$PWD/.tools/browsers" frontend/node_modules/.bin/playwright install chromium
PLAYWRIGHT_BROWSERS_PATH="$PWD/.tools/browsers" npm --prefix frontend run test:e2e
```

Browser tests auto-start a separate API, worker, and Vite using `.data/e2e`, listening only on loopback; tests do not access live product or model APIs by default. Live results and coverage are in `docs/testing.md`.

## Two independent modes

Copy `.env.example` to `.env` in the project root and edit locally; **never send credentials to chat, the frontend, or the repo**. After changing modes restart both API and worker; queued tasks keep their original mode, and a mode mismatch blocks.

| Data | Model | Meaning |
| --- | --- | --- |
| demo | scripted | explicit offline demo; no credentials, real tools process synthetic fixtures, fixed-rule ranking |
| demo | live | live Agent processes synthetic products; cannot claim live shopping data |
| live | scripted | live Shop / authorized eBay data + deterministic ranking; does not claim a model was called |
| live | live | both configuration gates must pass; any failure never silently degrades to demo/scripted |

Live gateway: `WP_MODEL_PROVIDER=wanqing`, `WP_CODEX_CONFIG` points to the current Codex config path, obtaining the Responses endpoint, deployment model, and credential env var name from the selected provider. Never print or copy credentials. `WP_ALLOW_MODEL_CALLS=true` explicitly allows potentially billable calls for new runs; each run makes at most 4 model requests with zero auto-retry. Explicit `WP_MODEL_NAME` / `WP_MODEL_BASE_URL` / `WP_MODEL_API_KEY_ENV` config is also supported. Details in `docs/live-integration.md`.

Live catalog: `WP_DATA_MODE=live`, `WP_LIVE_SOURCE=shop`, `WP_ALLOW_SHOP_CALLS=true`. No e-commerce token needed; read-only search and details. `backend/.venv/bin/python scripts/shop-smoke.py` verifies data alone without model calls.

Live eBay: set `WP_DATA_MODE=live`, `WP_LIVE_SOURCE=ebay`, `EBAY_ACCESS_TOKEN` (or `EBAY_CLIENT_ID` + `EBAY_CLIENT_SECRET` to auto-exchange an app token), `WP_EBAY_ENVIRONMENT=production` or `sandbox`, and confirm `WP_EBAY_ACCESS_APPROVED=true`, `WP_EBAY_STORAGE_APPROVED=true`, `WP_ALLOW_EBAY_CALLS=true`. These switches are **operator confirmations**, not proof of platform approval; app token scope and environment must be correct. Details in `docs/data-sources.md`.

Additional sources (none live-integrated; each needs its own credentials and three confirmation switches, see `.env.example`): `WP_LIVE_SOURCE=bestbuy` (Best Buy Products API, `BESTBUY_US` / USD, `BESTBUY_API_KEY`), `WP_LIVE_SOURCE=pdd` (Pinduoduo DDK, `PDD_CN` / CNY, `PDD_CLIENT_ID` + `PDD_CLIENT_SECRET`, experimental), `WP_LIVE_SOURCE=taobao` (Taobao Union, `TAOBAO_CN` / CNY, `TAOBAO_APP_KEY` + `TAOBAO_APP_SECRET` + `TAOBAO_ADZONE_ID`, experimental).

## Explicitly not implemented

Same-run authorization resume and merchant-reputation verification are not yet implemented. After clarification/authorization wait a new revision must be explicitly submitted with an independent budget; qualifying persisted evidence may be reused. Shopping chat can extract budget, purpose, minimum RAM/storage, condition, brand preferences, and exclusions from natural language into the draft; in live model mode the model extracts and validates, scripted mode uses rule fallback, and model failure falls back to rules without losing context. The structured form remains the editable basis for hard constraints; form submission does not include brand fields extracted in chat. MySQL is an optional backend and has no live-instance acceptance; live platform status is in the per-item list.

The full M3 fault matrix and production-grade reliability are not delivered; cancel prevents late writes but does not guarantee withdrawing requests already at the platform. Having revision, SSE, and tests does not mean all of M3 is done. No second live spec source, trading actions, or public deployment.

Price watches depend on the worker's periodic check; when a product source is unauthorized or the network fails, only the error is recorded and no price is fabricated. Shopping chat does not store per-turn conversation text, only the runs and session records it produces.

## Relevant endpoints

| Scope | Endpoints |
| --- | --- |
| Account | `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, `PATCH /auth/profile`, `POST /auth/personalization`, `GET /auth/devices`, `DELETE /auth/devices/{token_id}` |
| Data control | `GET /account/export`, `DELETE /account` |
| Memory | `GET /memories`, `GET /memories/recall`, `POST /memories`, `POST /memories/{id}/confirm`, `PATCH /memories/{id}`, `DELETE /memories/{id}`, `DELETE /memories` |
| Authorization | `GET /sessions/{id}/consents`, `POST /consents/{id}/decision`, `POST /consents/{id}/revoke` |
| Price watches | `GET /watches`, `POST /watches`, `PATCH /watches/{id}`, `POST /watches/{id}/pause|resume|cancel`, `GET /notifications`, `GET /watches/{id}/notifications` |
| Chat | `POST /sessions/{id}/messages`, `POST /runs/{id}/cancel` |

## Docs

- `docs/ui-redesign.md`: official open-source Agent UI references, result-first layout, and progressive disclosure design.
- `docs/decisions/0004-product-scope-and-english.md`: product-agnostic positioning, English UI, and supported-category boundaries.
- `docs/dag-executor.md`: DAG, Ref, execution, cache invalidation, and persisted interfaces.
- `docs/evidence-store.md`: trimmed evidence view and model/deterministic answer audit.
- `docs/preferences.md`: explicit preference management, SQLite / optional MySQL config, and isolation boundaries.
- `docs/implementation-plan.md`: milestones and acceptance boundaries.
- `docs/architecture.md`: data flow, API, domain contracts, processes, and state responsibilities.
- `docs/data-sources.md`: official basis, permissions, field limits, storage policy, live integration status.
- `docs/multi-source-operations.md`: live acceptance receipt, independent authorization and config steps for eBay / JD / Xiaohongshu.
- `docs/dependencies.md`: selections, compatibility, and security fix records.
- `docs/demo-guide.md`: normal / change / failure / insufficient-evidence / cancel-and-interrupt scripts.
- `docs/operations.md`: config, backup, cleanup, and recovery.
- `docs/decisions/0001-m0-m1.md`: key architecture decisions and scope adjustments.

The original `DEVELOPMENT_PROMPT.md` is kept unchanged. Source is publicly hosted on GitHub: <https://github.com/SZUKyrie/WorthPilot>; runtime artifacts and credentials such as `.env`, `.data/`, `.tools/`, `.venv/` are not uploaded.

Companion material: `docs/feature-parity.md` (five-capability comparison), `docs/core-walkthrough.md` (core code tour), `docs/interview-notes.md` (evidence-backed interview material), `docs/decisions/0003-dag-and-memory.md` (DAG and memory trade-offs). All are on disk; insufficient live integration is listed explicitly.

Live-call accounting for this batch: 2 for the formal acceptance; then a newly added test-isolation mistake triggered 1 Planner attempt, immediately interrupted, with no usage obtained and no product tools called. 3 model attempts recorded in total, not exceeding this batch's cap of 4; remaining authorization has been conservatively sealed and will not be called. The incident, fix, and ledger notes are in `docs/testing.md`; the accidental test call is not listed as a pass.
