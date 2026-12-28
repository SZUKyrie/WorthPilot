# Architecture and contracts

## Current architecture

The default is `WP_AGENT_ENGINE=dag`. API → persisted run → separate worker → LangGraph plan/execute/review/publish. The Planner produces a validated tool DAG, the executor handles bounded concurrency, Ref resolution, and scoped reuse, the Reviewer performs local replanning, and the EvidenceStore plus model/deterministic verification gate publication. The business database gains `execution_records`; preferences live in separate storage (SQLite by default, MySQL optional). The workbench reads actual persisted execution records and never shows a fabricated fixed diagram.

Implementation details are in `dag-executor.md`, `evidence-store.md`, and `preferences.md`; the guided tour is in `core-walkthrough.md` and the capability gaps in `feature-parity.md`. The new DAG has had a real model + Shop acceptance run, but source failures and insufficient evidence led the model to stop, so strict acceptance did not fully pass; the full receipt, call accounting, and the test-isolation incident are in `testing.md`.

## Historical M0/M1 architecture snapshot

The fixed pipeline, old model wrapper, and "M2 not yet implemented" statements below are kept only as an evolution record and do not describe the new default engine. The historical live action loop is documented in `decisions/0002-live-agent.md`; current status is governed by the current-architecture section and the technical docs listed above.

## Processes and data flow

```text
React + Ant Design (127.0.0.1:5173)
       │ REST / persisted SSE; Vite same-origin proxy
       ▼
FastAPI (127.0.0.1:8000)
       │ transaction commit: request revision + run + initial event
       ▼
SQLite business.sqlite3 ◄──── single separate worker + OS file lock
 sessions / requests / runs      │ atomic claim, budget counters, status re-check
 evidence / events              ▼
       ▲                 LangGraph fixed pipeline
       │            search → details → compare → report
       │                        │             │
       │                   write evidence  optional live model ranking
       └────────────────────────┘             │
                          deterministic report verification ◄─────┘
                       (the model only returns candidate IDs)

LangGraph → checkpoints.sqlite3: persistent state of the outer flow
```

Modular monolith; no microservices. The API does not run long tasks in in-request background tasks. A browser disconnect does not affect the worker. API-synchronous database work runs on FastAPI's thread pool; database work in SSE and the worker uses `asyncio.to_thread`; external HTTP is async and timeout-bounded. M1 tools run sequentially with concurrency 1; M2 adds bounded DAG concurrency.

## Framework vs. in-house boundary

- LangChain `ChatOpenAI.with_structured_output` handles model access; we do not write our own SDK. The OpenAI model name is server-configured, with strict JSON Schema, and tool calling and automatic retries disabled.
- LangGraph `StateGraph` / SQLite checkpointer store fixed-pipeline execution state; after a worker restart they resume interrupted tasks. Checkpoints are not the business database and not the event log; the database is always the source of business truth.
- In-house: structured requests, revisions/idempotency keys, task execution ownership, evidence permission boundaries, Decimal costs, three-state checks, tool budgets, stable comparison, and report publication.
- LangSmith network tracing is explicitly disabled in the execution context; business facts are not uploaded to tracing platforms by default. Model context contains only limited fields of currently eligible candidates and evidence IDs — no seller descriptions, full history, tokens, or raw responses.

## Domain contracts

`ShoppingRequest` is the request content; `RequestRecord` and `Run` wrap the server-side `owner_id`, `session_id`, and `revision`. M1 has only `laptop` and an explicit `EBAY_US / USD` choice. A missing market, currency, budget, or budget basis is saved as `waiting_for_input` and calls no tools.

M1 snapshot: natural-language hard-constraint extraction was originally not implemented; purpose was background information only, and RAM, storage, condition, and budget came from the editable form. Later we added chat hard-constraint extraction: the rules layer parses budget, purpose, minimum RAM/storage, condition, brand preferences, and exclusions from natural language; in model mode (live) the model extracts under a strict Schema and each field is validated before being merged over the rule result; in scripted mode or when the model fails, we fall back to rules. Brand constraints enter `ShoppingRequest` (`brands` / `excluded_brands`) and participate in `verification.compare`; missing brand evidence is recorded as unknown. Follow-up clarification resubmits as a new revision / new run, cancelling the old waiting task; this is not presented as LangGraph interrupt/resume.

`ProductCandidate` stores the concrete configuration; `Offer` separates source, item/variant identity, offer market/currency, Decimal list price, and fees. Unknown attributes are null; an item-only budget does not imply taxes or shipping are known; when comparing total cost, any unknown fee yields unknown, while a known subtotal exceeding budget can still be failed. Generic model names or titles are never guessed into variant specs.

`Evidence` is bound to owner / run / mode / market / tool execution ID and stores the actual read time, expiry, fact snapshot, and field references. Authoring dates in the synthetic catalog never pretend to be collection times. The offer TTL is a conservative local 15-minute display validity, not a platform transaction guarantee and not a cross-run caching policy.

Each hard constraint in `ComparisonResult` carries an evidence ID. failed takes precedence over unknown; only all-passed candidates enter the primary candidate set. Unsupported prices, links, specs, wrong recommendation IDs, and cross-owner/run/mode references are rejected before publication.

`DecisionReport` binds the request version and modes; at most 3 primary candidates, the rest stay in the table. scripted ordering follows explicit soft preferences, then ascending same-basis amounts, then stable candidate ID, without fabricating precise scores. In live mode the model may only return ID rankings of passing candidates; if the model fails we keep the programmatic comparison, the report explicitly shows partial results, and no model recommendation is published. Factual wording is always generated by program code.

## State, budget, and persistence

```text
submit → waiting_for_input | blocked | queued
queued → running | cancelled
running → succeeded | partial | failed | blocked | cancelled
waiting_for_input → cancelled (M1: follow-up details create a new revision)
terminal states cannot be written back to running / succeeded by a late worker
```

Each new revision is a fresh budget, tied to the same session. `Idempotency-Key` is unique within a session; same key + same request returns the same run, same key + different content returns 409; stale expected_revision returns 409. A new version cancels old non-terminal tasks in the same transaction. Historical reports stay readable but are never the new version's report.

The worker uses a file lock to enforce a single instance. Claiming and tool/model call counting use SQLite transactions and conditional updates; a random claim_token represents execution ownership. Failed attempts also consume budget. Defaults: at most 12 tool attempts, 1 actual model call, model output budget 512 tokens; at most 1 retry per tool, 15-second timeout, 120-second total active deadline. Only transient read-only errors are retried a bounded number of times; a Retry-After above 2 seconds stops retries for this round instead of calling early. SDK implicit retries are disabled.

After a user cancel no new calls are made; an in-flight read-only request is awaited up to its own timeout and its result is not published. M1 does not promise immediate network termination in flight. On worker restart, after acquiring the exclusive file lock, leftover running tasks are immediately re-queued and resumed from the checkpoint once claimed: completed steps are not re-run and budgets are not reset; a task auto-resumes at most 3 times, after which it is marked `failed` (`worker_interrupted`).

Before saving reports and evidence, the execution ownership, current revision, and session existence are checked. Clearing a session cascades deletion of business data and deletes the matching checkpoints; a still-running task re-checks deletion state at the end and cleans up late checkpoints. Crash leftovers still need offline maintenance — see operations docs.

## Resource API

| Path | Purpose |
| --- | --- |
| `GET /api/v1/health` | API / database readable; explicitly does not probe the worker |
| `GET /api/v1/capabilities` | Modes, configuration blockers, scope; exposes no credentials and does not fake a health probe over the network |
| `POST/GET /api/v1/sessions` | Create / list local sessions |
| `GET/DELETE /api/v1/sessions/{id}` | Query history / clear |
| `POST /api/v1/sessions/{id}/runs` | Submit a new request and persist a run; carries expected_revision and Idempotency-Key |
| `GET /api/v1/runs/{id}` | Status, counters, error, report |
| `POST /api/v1/runs/{id}/cancel` | Idempotent cancel of a non-terminal task |
| `GET /api/v1/runs/{id}/plan` | Fixed M1 step list |
| `GET /api/v1/runs/{id}/evidence` | Evidence for the current run |
| `GET /api/v1/runs/{id}/report` | Report; 409 if not yet generated |
| `GET /api/v1/runs/{id}/events?after=N` | Persisted incrementing events, at most 200 per page |
| `GET /api/v1/runs/{id}/stream?after=N` | SSE, compatible with Last-Event-ID; persisted before emitting |

M1 has no resume-from-old-waiting-point endpoint and does not wrap a full re-run under the same name. The frontend shows a reconnecting state on SSE failure and falls back to read-only polling; events are displayed from database facts and never request hidden chain-of-thought.

## Security boundary

There is only a local single-user identity, `local-user`, determined server-side. The repository layer filters by owner and is tested with a second identity, but there is no full login authentication, and public or multi-user use is forbidden. Loopback listening by default; Host / Origin and request body sizes are restricted; the model cannot declare tools, outbound URLs, code, or raise the budget.

Outbound traffic only goes to fixed eBay environment hosts and OpenAI hosts, without following HTTP redirects. eBay search returns at most 6 items per page, responses are limited to 1 MB, nesting depth 20, bounded strings; detail IDs must come from the current search. Item links are strictly allowlisted and HTTPS, with tracking queries removed; demo has no fabricated links. The frontend relies on React escaping and does not render source HTML.
