# Core code tour: two-layer graph, evidence, and preferences

Verified 2026-12-23. This tour follows the current default `WP_AGENT_ENGINE=dag`; the old `action_loop` is kept for compatibility. Implementation and offline tests are on record; the new version has had one real acceptance run, but only part of the chain was verified and strict acceptance did not fully pass. The basis is `.data/dag-live-acceptance/receipt.json`; detailed numbers are in `docs/testing.md`.

## 1. Two-layer graph seen from one request

Start with `backend/src/worthpilot/api.py`, `persistence.py`, `worker.py`, and `pipeline.py`. The API saves the request revision and run; the separate worker claims execution ownership, and `execute_run` checks mode, engine, and source gates before choosing the execution graph. The browser only reads events/results; it does no task scheduling.

```text
outer LangGraph: plan → execute → review → publish
                 ↑                 │
                 └──── replan ─────┘

inner tool DAG (template example, not every model plan):
 search → detail_0 … detail_5 → compare
          independent details share a layer, at most 3 concurrent
```

`DagShoppingAgent.graph` in `dag_agent.py` owns the outer rounds and decisions; `DagExecutor` in `dag.py` only executes one validated plan — it never calls models and never replans on its own. The SQLite checkpointer stores outer state; the business database stores requests, evidence, budgets, and execution records; having a checkpoint does not mean automatic recovery is implemented.

`plan` calls the structured Planner in live mode and uses the template in scripted mode. An invalid/incomplete plan may fall back to an explicitly labelled template; the fallback is never called a model success, and live data is never silently swapped for fixtures.

## 2. Why Ref is not an arbitrary tool call

`PlanStep` stores `step_id/tool_name/arguments/depends_on/goal`. For example, a detail step's arguments:

```json
{"item_ids":{"$ref":{"step_id":"search","path":["slots",0]}}}
```

That step must also declare `depends_on: ["search"]`. `search` outputs six slots, each zero or one candidate ID; an empty slot issues no detail request. Ref walks JSON dicts/lists only — no eval, attribute access, or string code interpolation.

`validate_plan` first checks unique IDs, the server's read-only tool allowlist, dependency existence, acyclicity, and that Refs only target declared ancestors. Static arguments are validated first; unresolved Refs only get the partial schema checks that are possible; after runtime resolution, the full Pydantic validation runs again. Custom validators are not falsely claimed to have run at the static stage.

The executor waits layer by layer in topological order, each layer bounded by a semaphore; an upstream failure is not replaced with an empty value to keep going — dependent steps record failure while independent branches can finish. Control exceptions such as budget/cancel propagate out. The shopping layer additionally restricts the plan to one search, at least one detail, and one final compare, and validates that detail IDs belong to the current search's allowed range.

## 3. Safe caching is a dependency closure

Read `DagExecutor._reuse_reason` and `DagShoppingAgent.result`. Reuse requires all of:

1. The tool is read-only and reusable, the previous step succeeded, and the result is not expired.
2. owner, session, market, currency, data mode, source, and authorization scope match; fingerprints are not authentication or digital signatures, and the persistence layer still needs access control.
3. The original step definition (including Ref and goal), normalized resolved arguments, tool version, TTL policy, output, and dependency fingerprints all match.
4. Every direct dependency also reused its previous result in this execution. This holds transitively, so if any upstream re-executes — even with identical output — all affected descendants re-run.

Result TTL is capped at the earliest dependency expiry; a hit never renews it. Shopping tools currently default to a TTL of 900 seconds; live caching is off by default and, even when enabled, cannot override source-storage permission. There is no complete "separate TTLs for price/stock/static specs" product policy yet.

`previous_execution` reads persisted records from an earlier DAG revision of the same owner and session; this is cross-revision reuse, not a cross-session product cache. Inputs that affect source queries — budget, condition, budget basis — enter the search/detail tool version fingerprint; the compare step is `reusable=False` and its version includes the full current request.

`before_step` only checks that the run is still valid and reserves no tool budget; a cache hit skips the tool wrapper. `on_result` completes before the next layer: reusing a search restores the allowed candidate range, reusing a detail copies it into the new run and rebuilds evidence references while keeping the original collected/expiry times. Compare therefore reads the new run's evidence instead of referencing the old report.

## 4. Budgets and stopping are not prompt promises

`Repository.reserve` checks run status, claim token, and current revision inside a transaction, then conditionally updates counters; concurrent branches share the same ledger. `Pipeline.tool` reserves before every actual attempt; allowed transient read errors are retried at most once, and retries count too. Compare is local computation and does not count as an external tool attempt.

`Settings` defaults: 3 review rounds, 2 replans, 12 tool attempts (the reference asked for 8), 4 model requests, concurrency 3, 15 seconds per tool, and a 120-second total active deadline. Planner, Reviewer, and answer audit share the model budget; replanning also checks the budget needed later, so these are upper bounds, not guaranteed rounds.

Reviewer suggestions must pass programmatic checks; no progress, repeated failure, or budget exhaustion stops the run. After a live stop decision no further LLM audit is appended, while rule verification is still kept. Authorization failure/clarification may wait for the user; follow-up details are submitted as a new revision and new run with an independent budget — resuming the same run in place is not yet possible.

Critical writes such as `record_execution/save_evidence/finish` re-check valid execution ownership in a transaction, preventing late writes after cancellation or a new revision. Requests already on the wire to a platform are not guaranteed to be withdrawn; a worker restart is also not the same as automatic recovery of old tasks.

## 5. Evidence comes before recommendation

`Pipeline.details` saves `Evidence`: scope, source entity, fact snapshot, collected/expiry times, tool ID, and field references. `verification.py` compares with Decimals and explicit price bases, producing `passed/failed/unknown`; an unknown fee is not zero, a title is not proof of specs, and recommendations only come from candidates passing every hard constraint.

`evidence_store.py` is a scoped view over evidence already read — it owns no database or network. Ordinary observations default to at most 6 items and 24,000 characters; answer audit to at most 18 items, still within the character budget. These are character budgets, not token budgets. Non-critical text may be trimmed; facts like amounts, IDs, and links may never be truncated — an item that does not fit is omitted entirely with a stated reason.

`audit_answer` runs rule checks, then optional LLM audit, then rule checks again to catch expiry or report changes during the audit. Receipts distinguish `llm_and_rules` from `rules_fallback`; an explicit model rejection or reference mismatch cannot be laundered into a pass by falling back. Only allowed cases such as model unavailability or budget exhaustion fall back; cancellations and program errors are not disguised as audit success. Audit only constrains structured facts and does not vouch for arbitrary free text or seller claims.

XHS experiences are shown in a separate subjective section marked as untrusted external content and can never become evidence for prices, specs, or hard-constraint passes; their authorization and live-integration status are independent of product sources.

## 6. Long-term preferences are not automatic user profiling

`preferences.py` stores enum soft preferences keyed by `(owner_id, category)`; owner comes from the server, and the only public category is laptop. API: `GET/PUT/DELETE /api/v1/preferences/laptop`; PUT requires `confirmed:true` and `expected_revision`; DELETE takes the query parameter `expected_revision` with no body.

Updates are revision-conditional writes; conflicts return 409; deletion clears the content and bumps the version, keeping a tombstone so old writes cannot resurrect it. Deletion is not a secure disk/backup erase. Default is separate SQLite; `WP_MEMORY_DATABASE_URL` can explicitly select MySQL, which has not been tested against a real instance and does not migrate the business database or checkpoints.

`frontend/src/PreferencesPanel.tsx` only saves after explicit confirmation, and only clicking apply changes this session's soft preferences; `App.tsx` therefore does not change hard constraints like budget, market, or currency. A conflict refreshes saved state but does not auto-retry the write. Cross-session persistence does not mean multi-user login is implemented.

## 7. How to verify without exaggerating

- `frontend/src/ExecutionPanel.tsx` shows real persisted rounds, Refs, statuses, reuse reasons, and the separate audit receipt from `/api/v1/runs/{id}/execution`; empty historical records do not get fabricated plans.
- The fixture case in `backend/tests/test_dag_pipeline.py` uses 7 tool attempts the first time and 0 after changing the minimum RAM; search/detail are reused while compare recomputes. 8 template nodes are not 8 external calls, and 7→0 is not a claim of lower model cost or online performance.
- Read the offline assertions in `backend/tests/test_dag.py`, `test_dag_security_integration.py`, `test_evidence_store.py`, and `test_preferences.py`, and check `docs/testing.md` for execution results; writing this document made no real model/API calls.
- Full natural-language multi-turn chat, same-run resume, and multi-user authentication are still not delivered; eBay/JD/XHS are blocked on permissions, and the live Shop source is US/USD only. The old engine's live receipts cannot prove full acceptance of the new DAG.

In this round the live model produced an 8-node Ref plan (`origin=model`); some detail failures made the compare node dependency_failed. The report still ran deterministic comparison over the 3 real persisted evidence items, all `unknown`. The model Reviewer returned `stop`, no recommendation, and no further LLM answer audit was requested. The rule receipt is `valid` but the method is still `rules_fallback/model_not_requested`; the business run is `partial`, and strict acceptance is `failed` because `answer_audit` did not pass. The three statuses describe business results, rule verification, and acceptance coverage respectively and cannot be merged into "all passed".
