# Ponder five-capability comparison

Check date: 2026-12-23. "Ponder" here refers to the five reference requirements the user provided; it does not mean the external project's source, production results, or metrics were checked. The current implementation is the basis; `DEVELOPMENT_PROMPT.md` is kept as the original goal.

Code and offline tests are complete; the new DAG has run one round of real testing, but only part of the chain was verified and strict acceptance did not fully pass. Basis: `.data/dag-live-acceptance/receipt.json`; detailed record in `docs/testing.md`, summary in `README.md`. The historical `action_loop` real model + Shop receipt cannot stand in for new-DAG acceptance.

## How to read this round's real acceptance

Wanqing made 2 actual model requests, Shop made 8 tool attempts, 7687 tokens total. The model generated an 8-node Ref plan (`origin=model`); details 3 succeeded, 3 failed (2 `parse_error`, 1 `unavailable`), compare node `dependency_failed`. Kept 3 real evidence items, deterministic comparison all `unknown`, model Reviewer explicitly `stop`, no recommendation.

Business run status is `partial`; final rule verification `valid`, but audit method `rules_fallback`, reason `model_not_requested` — not an LLM audit success. Of 8 strict checks, 7 passed, `answer_audit` did not pass, so receipt `status=failed`. This is a real-tested partial chain, not a full three-stage acceptance pass, and real-source replanning/cache savings were not verified either.

After formal acceptance there was no blind full re-run, and the boundary of no LLM call after `stop` was not broken to satisfy acceptance items. A subsequent test-isolation mistake triggered 1 more model attempt, interrupted and fixed, total 3 attempts within the approved 4; remaining authorization conservatively sealed. The incident is not recorded as a successful acceptance; accounting in `docs/testing.md`.

## 1. Dynamic DAG, Ref, and controlled execution

- `backend/src/worthpilot/dag_agent.py`: live Planner outputs a structured plan; `dag.py` validates the read-only tool allowlist, params, unique IDs, dependencies, cycles, and Ref, and re-validates params fully after resolution.
- Ref can only read JSON fields / list elements from declared ancestor successful results; no expression evaluation, no reading arbitrary objects. Layered concurrency at most 3; upstream failure blocks dependent steps, independent branches still keep results.
- Invalid or incomplete model plans may explicitly degrade to a safe template, recording `origin=template` and a warning; scripted already uses templates and is not advertised as model planning. Other model/permission errors cannot be freely swallowed, nor data mode silently switched.
- The shopping plan is limited to one search, details, and final comparison; not a general code executor. Test entry: `backend/tests/test_dag.py`, `backend/tests/test_dag_pipeline.py`.

## 2. Reviewer and partial replanning

- Reviewer may return `finish/replan/clarify/stop`; the program then checks recommendation eligibility, evidence references, and budget, and cannot relax hard conditions.
- `StepResult` is persisted to `execution_records`. Reuse accepts only successful, read-only, cache-allowed, unexpired results whose scope/plan/params/version/dependency fingerprint matches; all direct dependencies must also be reused this round, with the rule applying recursively.
- When an upstream re-executes, even if it returns the same output, downstream re-executes too; independent unaffected branches may be reused. Compare node always recomputes; reused search/detail evidence does not refresh collection time.
- Step cache is limited to the same owner, same session round or revision; what crosses sessions is preferences, not product results. Live cache is off by default and still bounded by source storage permission.
- Test entry: `backend/tests/test_dag_pipeline.py`, `backend/tests/test_dag_security_integration.py`.

## 3. Bounded loops and authorization wait

| Budget dimension | User reference | Current config default |
| --- | --- | --- |
| Reviewer rounds | 3 | 3 |
| Replans | 2 | 2 |
| External tool attempts | 8 | 12 |

`config.py` and `pipeline.py` use 12 tool attempts rather than claiming an exact copy of the reference's 8. The template is 1 search + at most 6 details; the remainder can be used for bounded read retries/re-checks; retries count toward the shared budget. Also default 4 model requests, 3 concurrency, 15 s per tool, and 120 s total active time limit. The caps constrain each other, so not every run can exhaust all 2 replans.

Quota is reserved first inside a transaction by `persistence.py`. Stops on no progress, repeated failure, budget exhaustion, or cancellation; no model answer audit after a terminal decision. Authorization expiry or needed clarification can enter a waiting state, but handling them needs an explicitly submitted new revision / new run with independent budget; same-run in-place resume is not yet implemented.

## 4. EvidenceStore and answer verification

- `domain.py`, `pipeline.py`, `evidence_store.py` keep offer source, entity/variant, currency, amount basis, link, collection/expiry time, tool and field references. Unknown fees are not zero, hard conditions use `passed/failed/unknown`.
- EvidenceStore is a bounded evidence view of the current run, not another database; the model only sees projections with trimming metadata, not unbounded raw text. Facts such as amounts, IDs, links are not truncated — if they don't fit, the whole item is omitted and marked.
- `audit_answer` runs deterministic checks before and after model audit. Allowed cases like model unavailable/timeout/budget produce `rules_fallback`, not claiming LLM pass; explicit model rejection or evidence mismatch blocks publishing.
- Xiaohongshu XHS only provides untrusted subjective experience hints, does not enter offer/spec hard-condition facts, and cannot change tool permissions. Test entry: `backend/tests/test_evidence_store.py`, `backend/tests/test_experiences.py`.
- From 2026-12-26: F3 local Xiaohongshu MCP research (consent first, query only if logged in, no bypassing login/captcha/risk control) and F5 JD browser fallback (dedicated browser profile + JD login state + explicit user consent, read-only search-page display price, not the official API, refusal stops and uses no other automatic entry) basic versions implemented, offline tests only, no live verification yet. See `docs/xiaohongshu-integration.md`, `docs/jd-integration.md`.

## 5. CommerceAdapter and cross-session preferences

- `adapters.py`'s `CommerceAdapter` unifies search, details, retrieval of valid candidate scope, capability and health interfaces; there are Demo, Shop, eBay, JD implementations. Implementing the interface does not mean platform authorization or real acceptance was obtained.
- `preferences.py` persists by server-side owner + category; public API only `laptop`. Only saves explicitly confirmed `lower_price/more_ram/more_storage`, never budget, profile, or chat inference.
- `PreferencesPanel.tsx` separates viewing, confirming save, explicit apply, and delete; apply only changes soft preferences and cannot override hard conditions. Revision-conditional writes and delete tombstones prevent old requests from restoring content.
- The reference solution uses MySQL; this project defaults to separate SQLite, MySQL optional, not live-tested on MySQL; offline dialect tests are not the same as instance acceptance. See `docs/preferences.md`.

## Capabilities that must not be claimed

- Shopping chat can extract and accumulate hard conditions (budget, purpose, minimum RAM/storage, condition, brand preferences and exclusions): in model mode the model extracts with field validation, scripted mode uses rule fallback, model failure falls back to rules; brand conditions participate in comparison, missing brand evidence is recorded as unknown. The structured form remains the editable entry; form submission does not carry chat-extracted brand fields.
- Local single-user, owner bound by the server; not a launched multi-user authentication system.
- Checkpoints, revision, and cancel protection do not equal same-run authorization resume; worker crash recovery is implemented (re-queue, checkpoint resume, up to 3, beyond that marked failed), but not equal to the full M3 fault matrix.
- eBay, JD, XHS each have permission/config blockers; Shop real shopping source is US/USD only (`SHOP_US`), no cross-currency mixing, FX conversion, or cross-market landed-total promises.
- The offline fixture's 7→0 tool attempts only proves reuse behavior for that case, not online cost savings, QPS, accuracy, or user-scale data.
