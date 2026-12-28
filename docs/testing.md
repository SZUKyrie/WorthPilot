# Test record

Execution date: 2026-12-23. Environment: macOS arm64, project-local Python 3.12.16, Node 24.14.0. After the fix, default tests use temporary or isolated local databases and do not call live product or paid model APIs. This round had a test-isolation mistake; actual usage and the fix are recorded separately, without hiding the accidental call.

## Coverage boundaries

- Domain: Decimal, currency, unknown fees, condition, variant, stale evidence, preference ordering, clarification on missing key parameters.
- Repository: persistence, atomic claim and budget, repeated submission, revision, late writes, owner isolation, deletion, and interrupted state.
- Fixed flow: actual fixture tool reads, event order, evidence saved before comparison, SQLite checkpoints, full re-run, source failure / partial / stale / empty results, budget exhaustion.
- Answer verification: tampered price, spec, link, recommendation scope, owner, or verification status are all rejected.
- eBay contract: synthetic responses + MockTransport, identity, variant, explicit specs, missing fields, authorization, rate limiting, timeout, response size / depth, no redirect following, link allowlist.
- Model contract: OpenAI Responses SDK MockTransport streaming strict JSON actions, LangGraph observation loop, budget exhaustion, cancellation, invalid ID, credential reference; model failure keeps evidence but does not publish a fabricated report.
- Shop contract: anonymous JSON-RPC search/details, amount units, concrete SKU, link boundaries, description capacity conflict, abnormal responses, live data and Agent integration (offline stand-in), 24-hour cleanup.
- API: create / query / cancel / clear, idempotency / version conflict, config blocking, SSE cursor, request origin and size boundaries, errors do not echo sensitive input.
- Frontend: independent modes, unknown fees and no recommendation, evidence details, cancel / blocked tags, required conditions, condition editing.
- Browser: real page → local API → separate worker → fixture tools → comparison and evidence; editing conditions and history; unknown total cost; mobile.
- DAG: dynamic plan contract, Ref, dependencies / cycles, parameter re-validation, topological layered concurrency, dependency failure and sibling preservation, shared budget, scope / TTL / version invalidation, cross-revision reuse.
- Reviewer / answer audit: partial re-check, independent round budget, no-progress / repeated-failure stop, authorization and clarification wait; model and deterministic verification, safe handling of response streams missing completed, no model audit after stop.
- Preferences: persistence, user/category isolation, explicit confirmation and application, concurrent version conflict, deletion tombstone; real MySQL tests explicitly skipped.

Capabilities not covered or not implemented are not listed as passed: full fault matrix, public deployment. Same-run clarification/authorization resume, and checkpoint resume after worker restart (including cross-account tasks and the resume-count cap) are implemented and have offline tests. Basic SSE cursor and browser refresh do not equal a comprehensive network-failure / browser-reconnect stress test. The new DAG has run one round of real acceptance under the user's new authorization, but not a full pass; the historical action-loop acceptance cannot stand in for it. See below.

## Final execution results

The following commands were actually executed, not expected results:

| Check | Actual result |
| --- | --- |
| `WP_RUN_LIVE_TESTS=0 WP_RUN_MYSQL_PREFERENCES_TESTS=0 backend/.venv/bin/pytest backend/tests -q` | **740 passed, 3 skipped**, 17.34 s; two live connections and one live MySQL smoke test skipped; final offline rerun after the isolation fix |
| `backend/.venv/bin/ruff check backend scripts/dag-live-acceptance.py` | **Passed** |
| `backend/.venv/bin/ruff format --check backend scripts/dag-live-acceptance.py` | **Passed**, 45 Python files formatted |
| `npm --prefix frontend run test -- --reporter=dot --maxWorkers=1` | **66 passed**, 6 test files, 26.74 s; includes new failure receipt and old-receipt isolation, anti-fabrication pass, and existing workbench regressions |
| `npm --prefix frontend run build` | **Passed** TypeScript and Vite; one large chunk warning remains |
| `PLAYWRIGHT_BROWSERS_PATH="$PWD/.tools/browsers" npm --prefix frontend run test:e2e` | **4 passed**, 20.1 s; Chromium + API + separate worker, no API stub; explicit demo/scripted/dag, 7→0 reuse and preference save/apply/delete |
| `.tools/uv/bin/uv audit --project backend` | Historical M0/M1 record: 69 dependency packages audited, no known vulnerabilities; not re-run in this increment |
| `npm --prefix frontend audit --registry=https://registry.npmjs.org` | Historical M0/M1 record: 0 vulnerabilities; not re-run in this increment |
| `.tools/uv/bin/uv lock --project backend --check --offline` | **Passed**, 71 packages, lock matches config |
| `bash -n scripts/setup.sh scripts/dev.sh scripts/e2e-backend.sh` | **Passed** shell syntax check |
| Common credential-pattern scan of local source and lock files | Historical record: no matches for real-key-like content; not re-run, not a complete security audit |

Browser tests produced and manually reviewed `frontend/test-results/workbench-desktop.png` and `frontend/test-results/workbench-mobile.png`. These are screenshots of the local app running, not static mockups; the images are git-ignored build artefacts. The mobile assertion checks no horizontal page overflow; the wide comparison table scrolls inside its own container.

The new default DAG fixture first had 7 tool attempts, 0 actual model calls, 6 evidence items; after changing only the minimum RAM, search and details were reused, tool attempts were 0, and comparison was recomputed. A new run rebuilds references but does not refresh collection time. Partial re-check test: details failed twice temporarily; the first round made 8 data attempts, the second round only re-checked that detail once and reused the rest (9 total); this is not an average online saving. The old fixed flow still has an explicitly configured historical regression and is not mixed into DAG acceptance.

Cancel/delete/new-revision tests cover late writes of evidence and execution records. Found and fixed in this round: the execution-record write transaction lacked BEGIN IMMEDIATE, redundant model audit after stop, and the SDK throwing RuntimeError on truncated/failed response streams without normalization. First failures are not recorded as success; reruns passed after the fix.

Intermediate failures and fixes: initial dependency incompatibility between aiosqlite and the checkpoint interface broke the loop, fixed via version change; the first SDK contract test's HTTP client stand-in was not a valid type, fixed by subclassing the real AsyncClient; the browser package had not finished downloading on the first browser launch so 3 tests did not start; after download, re-running with the Chromium channel passed. These failures were not counted as success.

The build currently includes about 1.03 MB uncompressed main JS chunk (about 332 KB gzip); Vite warns over 500 KB; no production-grade code splitting or first-screen performance optimization yet. Historical audit results only cover known vulnerabilities recognizable in the database at that time, not a guarantee of no vulnerabilities; dependency audit was not re-run this increment.

Increment focus this round: 22 acceptance-script decision/ledger tests and 126 receipt safe-read tests all passed offline. When running browser and full tests concurrently, one existing frontend preference test hit a 5 s timeout; timeout was not relaxed nor behavior changed; re-running the full frontend suite alone passed 66 tests, then the build passed. The first hand-written read-only browser check used the wrong region name locator; corrected to the actual `aria-label`, passed; no product logic changed or real task triggered.

## Real connections

The local API health check passed after the upgrade; default engine is dag, still live/live; historical runs keep engine action_loop. The read-only Chromium check at that time successfully opened the old report and the "new DAG not yet live-verified" notice, 0 write requests, 0 page exceptions, screenshot `.data/live-acceptance/upgraded-readonly.png`. Later the user separately authorized at most 4 model requests, and the independent new-version acceptance below was executed; the old ledger was never reset.

### New DAG: real execution, but full acceptance did not pass

Starting 2026-12-23 10:08 UTC, actually ran `backend/.venv/bin/python scripts/dag-live-acceptance.py --allow-model-requests 4`. The script starts a separate API and worker, uses `.data/dag-live-acceptance`; does not overwrite old data, does not modify `.env`, does not mix in fixtures.

| Item | Actual result this time |
| --- | --- |
| Engine, mode and source | `dag` / `live` data / `live` model / Shop US USD |
| Model | 2 requests: real Planner + Reviewer; input 6,953, output 734, total 7,687 tokens; cost unknown |
| Dynamic plan | `origin=model`, search + 6 details + compare, 8 nodes total; real Ref, not a template downgrade |
| Product tools | 8 attempts, including one source-error retry; details 3 succeeded, 3 failed |
| Source failures | Two `parse_error`: no verifiable USD concrete SKU and merchant link; one `unavailable`: tool returned an error, retry still failed |
| Evidence and report | 3 real Shop evidence items; RAM/storage evidence insufficient, all 3 `unknown`; compare node dependency failed, report `partial`, 0 recommendations |
| Reviewer | Actual model chose `stop`, did not relax hard conditions, did not guess config from title |
| Answer audit | `rules_fallback` / `valid` / `model_not_requested`; respected the boundary of no model request after stop |
| Acceptance conclusion | 7 of 8 checks passed, LLM answer audit not completed, strict receipt status `failed`; cannot claim full acceptance pass |

Run ID: `568ebc7f-4f19-4081-8aca-c6c1670b08f5`. Raw structured receipts in `.data/dag-live-acceptance/receipt.json` and `receipt-001.json`, containing the actual plan, steps, review, stop, audit, evidence and usage; the separate ledger `authorization.json` first entry records the 2 formal-acceptance calls consumed. Locks and reserve-first policy prevent concurrent/crash resets of the quota.

At the end of formal acceptance 2 credits remained, not enough to re-run Planner + Reviewer + LLM audit completely, and missing fields from real sources cannot be "fixed" by guessing. Did not relax link validation, force a model recommendation, or call the model after `stop` to make acceptance green. Real model access, dynamic planning, and real data access now have evidence; reliably obtaining qualifying products and completing the LLM audit remain for later acceptance.

### Test-isolation incident and accounting

2026-12-23 10:11:56 UTC, while adding a "do not start when remaining < 3" regression test, the guard-branch patch did not apply but the test patch did; the test did not replace the real collect function first and wrongly started a separate API/worker. On discovery the test was interrupted immediately and the subprocess killed, stopped 10:12:05 UTC. The database records 1 Planner attempt, 0 product tools, no completed model usage event; this is neither a test pass nor a successful acceptance. Interruption cannot guarantee withdrawal of a request the gateway already received; token count and cost unknown.

Fix: completed the remaining-quota check; the test module now automatically forbids `subprocess.run`, `subprocess.Popen`, and real HTTP clients, and replaces that test's `collect` with a failing sentinel. This verifies budget behavior and ensures future guard regressions fail instead of calling the real gateway. The original incident database read-only snapshot and redacted notes are retained at `.data/dag-live-acceptance/test-isolation-incident.sqlite3` and `test-isolation-incident.json`.

This batch totals **2 completed + 1 interrupted = 3 model attempts**, not exceeding the user's approved cap of 4. The shared ledger's second entry conservatively reserves the remaining 2 credits, total reserved 4; this is not a claim of 4 actual calls, but closing the remaining quota to prevent further calls. The old ledger and formal acceptance receipt were not rewritten. Afterwards only isolated offline tests and local read-only checks were run, no external model or product calls.

### Local read-only display review

Used the real frontend and a temporary local API to read the new isolated acceptance database, without starting a new worker or run. The browser forwarded GET to that API and did not synthesize responses; all write requests and external browser network requests were blocked. It showed a yellow "new DAG tested but not fully passed" banner, 7/8, 8 model plan nodes, rules fallback, and zero recommendations; 0 page exceptions, 0 write requests, 0 external browser requests. Screenshot `.data/dag-live-acceptance/read-only-workbench.png` was reviewed; the check receipt is `read-only-ui.json`; this is only a successful read-only UI verification and cannot override the `failed` real acceptance.

The temporary API used for the check was shut down. The resident local API / worker still use the original `.data/live-acceptance`, old sessions fully preserved, `.env` unchanged; the new API restarted, capabilities really returns `dag_live_verification=incomplete`. Original requirements document hash unchanged.

`backend/tests/test_live.py` two smoke tests are skipped by default and need explicit `WP_RUN_LIVE_TESTS=1` plus each one's config, credentials, and authorization. eBay still not live-tested. The cause of the early Wanqing probe's native-tool HTTP 400 is still unknown; later with extra user authorization the new structured-action Agent was live end-to-end verified: 4 model requests, 8 tool attempts, 4 product evidence items, 2 passed, 2 unknown, report partial, source errors not hidden. `.data/live-acceptance/receipt.json` keeps the real report, usage, and events.

`scripts/shop-smoke.py` **really went online** and completed catalog search + two SKU reads: 3 data calls, 6 search results, 0 model calls, passed; receipt at `.data/shop-smoke.json`. Then using the actually running API and workbench, opened the existing real acceptance report in Chromium, confirmed two main candidates, source-blocked tags and expiry notice visible, and saved `.data/live-acceptance/live-workbench.png`; that read-only UI check did not trigger model requests.

Final Shop regression on 2026-12-23 08:57 UTC ran 3 more read-only data calls, still passed, 6 search results, 0 model calls; the updated field-scope parse receipt is saved at `.data/live-acceptance/shop-smoke.json`.

JD 64 items and Xiaohongshu 65 adapter contract tests are offline MockTransport tests, not real authorization or note/product integration for those two platforms. Integration tests also cover routing by requested market, JD/CNY isolation, MCP HTTP sharing the tool budget, clarification on missing concrete model, and unconfigured/not-logged-in experience source not fabricating notes while keeping the price report. Platform credentials and a logged-in MCP remain independent external blockers, see `multi-source-operations.md`.

fixture / MockTransport return values are constructed by the project and cannot prove account capabilities. No claims of performance improvement percentages, statistical percentiles, production stability, or cost savings.

## 2026-12-24: result-first UI redesign

This round changed only frontend, frontend tests, and related docs; did not modify backend business logic, platform permissions, or real acceptance receipts. References and design in `ui-redesign.md`.

| Check | Actual result this round |
| --- | --- |
| `npm --prefix frontend test -- --reporter=dot --maxWorkers=1` | **69 passed**, 6 files, 36.54 s |
| `npm --prefix frontend run test:e2e` | **7 passed**, 36.2 s; isolated demo/scripted/dag API, worker and Chromium |
| `npm --prefix frontend run build` | TypeScript + Vite passed; about 1.03 MB main JS chunk warning remains |

Coverage: first-screen capability note and required input; advanced filters and source panel expandable; hidden fields auto-expand on failed validation; results before workflow; workflow collapsed by default, resets on run change, polling does not change collapse choice; collapsing adds no task submission or tool/model count; keyboard Enter/Space; errors, cancel button and actual counts stay visible when workflow hidden; recommendation collapses full comparison, no recommendation keeps reason visible; 390px mobile no horizontal overflow, wide table scrolls only in its container. Existing evidence, condition edit, history, and preference save/apply/clear flows pass.

Actual browser screenshots reviewed and copied to `.data/ui-redesign/desktop-start.png`, `.data/ui-redesign/desktop-result.png`, `.data/ui-redesign/mobile-start.png`, `.data/ui-redesign/mobile-result.png`. All are clearly labelled demo runs, not real product integration screenshots. Full expanded screenshots remain in `frontend/test-results/`.

Intermediate failures were not counted as passes: first browser run lacked Chromium, re-run after installing the pinned test browser; new assertion did not account for Ant Design required asterisk entering the accessible name, selector fixed; a dev hot reload interrupted a polling test, full re-run passed after source stabilized. Preference unit test once exceeded the original 5 s limit; switched to the corresponding label query to avoid repeatedly traversing the whole page, without relaxing timeout or removing behavior assertions; full suite passed. Existing Ant Design deprecation notices remain.

This round made no real product or paid model calls and did not re-run the full backend suite; the earlier 2026-12-23 backend results and incomplete real DAG acceptance remain unchanged.

## 2026-12-24: Product-wide positioning and English interface

This later change corrects the computer-only branding without claiming unsupported categories work. Navigation, controls, dates, validation, newly generated reports, execution messages, and diagnostics are English. Original merchant content, user input, and historical persisted records are preserved. Project-authored demo display names are English and remain explicitly fictional.

| Check | Recorded result |
| --- | --- |
| Frontend `npm test -- --reporter=dot --maxWorkers=1` | **73 passed**, six files, 37.23 seconds |
| Frontend `npm run test:e2e` | **7 passed**, 36.6 seconds; isolated demo/scripted/dag API + worker + Chromium |
| Frontend `npm run build` | TypeScript and Vite passed; existing approximately 1.04 MB JS bundle warning remains |
| Backend tests with both real-test opt-ins disabled, `-m 'not live'` | **754 passed, 3 deselected**, 15.87 seconds |
| Backend opt-in guards, both opt-ins disabled, `-m live` | **3 skipped, 754 deselected**; no real dependency calls |
| Backend Ruff lint and format checks | Passed |

New checks cover generic product branding, disabled unsupported categories, English API-error fallback, en-US dates, English fresh demo reports and workflow narratives, unchanged original-language evidence, and unchanged historical reports. Required category submission remains `laptop`; the UI does not substitute another category silently. Fourteen backend localization regressions exercise both execution engines and protect original source/user text.

Desktop and mobile screenshots were inspected and retained in `.data/ui-english/desktop-start.png`, `.data/ui-english/desktop-result.png`, `.data/ui-english/mobile-start.png`, and `.data/ui-english/mobile-result.png`. These are labelled demo runs, not new real-source acceptance. Folding, cancellation, history, evidence, preference management, and mobile no-overflow checks remain green.

No real shopping calls, paid model calls, credential changes, historical-data rewriting, or production deployment occurred. Existing API/worker processes must be restarted to load backend message changes; existing reports remain in their original language. The incomplete historical live DAG acceptance is unchanged.

## 2026-12-26: worker crash recovery and hard-condition extraction in shopping chat

This round completed two items: leftover running tasks after a worker crash are re-queued and resumed from checkpoint (up to 3 automatic resumes; beyond that marked `failed` / `worker_interrupted`; claiming and reclaiming cover all accounts); shopping chat extracts hard conditions (budget, purpose, minimum RAM/storage, condition, brand preferences and exclusions). In live mode with model calls allowed, the model extracts under a strict Schema with per-field validation and overlays the rule result; in scripted mode or when the model is blocked only rules are used; model failure falls back to rules (`rules_fallback`) without losing conversation context. Brand conditions are written to `ShoppingRequest` and participate in `verification.compare`; missing brand evidence is recorded as unknown.

| Check | Actual result this round |
| --- | --- |
| `backend/.venv/bin/python -m pytest -q` | **1161 passed, 3 skipped**, 27.53 s (34 new in `tests/test_chat_constraints.py`) |
| `backend/.venv/bin/python -m ruff check src tests` | Passed |
| `backend/.venv/bin/python -m ruff format --check src tests` | 78 files already formatted |
| `npm --prefix frontend run test` | **86 passed**, 7 files, 34.84 s |
| `npm --prefix frontend run build` | TypeScript + Vite passed; about 1.08 MB main JS chunk warning remains |

Coverage: rule parsing of RAM/storage minimums and out-of-range values ignored, brand include/exclude markers (neutral mentions ignored, later one overrides, up to 3), condition ("don't mind used" → any, "no used" → new), multi-turn merge accumulation and `to_request` contract defaults, category shopping; model path verified with a monkeypatched `request_structured` stand-in for observation data and prompt boundaries, field sanitization (invalid category/market, NaN budget, out-of-range numbers, brand dedup and truncation, usage/preference allowlist), market-derived currency, model failure fallback, no call when not live / not allowed, running event-loop compatibility, chat flow returning `constraint_source`; `ChatConstraints` rejects extra fields; `ShoppingRequest` brand validation and `compare` brand/excluded-brand three-state checks. Worker recovery covered by `tests/test_worker.py`.

With explicit user consent, a live model extraction verification was then run with real quota: 5 model calls total (same rich-text message twice, two-round conversation in a temporary database twice, raw model output check once), no worker started, no product calls, no unblocked run produced. The first real call showed the model returning Chinese brand aliases (`联想`/`宏碁`) duplicated against the rule layer's English canonical names (`Lenovo`/`Acer`); `constraints.py` now normalizes lexical aliases to canonical names with tests added, and re-test output `brands=['Lenovo']`, `excluded_brands=['Acer']`. Real two-round conversation: round 1 `question` (`awaiting=market`, `constraint_source=model`, purpose "Video editing and occasional gaming", budget 7500, usage matched gaming and design and video editing); round 2 `run_created` (`JD_CN`/CNY, budget basis item, RAM 32, storage contract default 512, brand Lenovo, excluded Acer, condition contract default new). That run ended `blocked` because the local live source is Shop (`SHOP_US` only) and `JD_CN` is unconfigured — expected blocking, not an error. Live Shop details do not return a brand field, so brand conditions are unknown without brand evidence.

## 2026-12-26: F3 Xiaohongshu consent-based research + F5 JD browser fallback

This round was offline tests only; no real browser started, no real Xiaohongshu MCP connection, no model or product API calls.

| Check | Actual result this round |
| --- | --- |
| `backend/.venv/bin/python -m pytest -q` | **1216 passed, 3 skipped**, 29.72 s (35 new in `tests/test_jd_browser.py`; `tests/test_research.py` was in the previous round) |
| `backend/.venv/bin/python -m ruff check src tests` | Passed |
| `backend/.venv/bin/python -m ruff format --check src tests` | 83 files already formatted |
| `npm --prefix frontend run test` | **86 passed**, 7 files, 35.5 s |
| `npm --prefix frontend run build` | TypeScript + Vite passed; about 1.08 MB main JS chunk warning remains |

Coverage: F3 consent request (no MCP connection before consent), execution after allow, denial/blocking does not fabricate notes, no matching terms `needs_terms`, does not jump to JD login; F5 config gate, address allowlist, search-page HTML parsing (SKU/title/display price, strikethrough price ignored, invalid rows skipped), low-frequency interval and cache boundaries, captcha/risk-control page stops and backs off without retry, login page opens a dedicated window and keeps consent unexecuted, resume after allow, denial revokes and makes no further request, Demo mode keeps the existing queued run, both chat and API consent-reply entry points. All are fake-driver/fake-clock offline tests and do not prove real platform page structure, login state, or risk-control behavior.
