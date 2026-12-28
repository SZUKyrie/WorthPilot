# ADR 0003: default DAG engine and explicit cross-session preferences

Date: 2026-12-23.

Status: implemented with offline verification. The new DAG has had one live run, but only part of the chain was verified and strict acceptance did not fully pass; the basis is `.data/dag-live-acceptance/receipt.json`, with details in `docs/testing.md`. Real MySQL has not been tested. ADR 0002's `action_loop` + Shop historical live receipt is not part of this new-engine acceptance.

## Background

The original `DEVELOPMENT_PROMPT.md` requires dynamic DAG, Ref, local replanning, evidence constraints, and budget control; ADR 0002's structured-action loop opened the real read-only path, but could not yet express parallel dependencies or persisted branch reuse. The user further raised Ponder's five reference areas: controlled DAG, Reviewer and safe reuse, bounded loop / authorization waiting, evidence audit, and commerce adapters with cross-session preferences.

This aligns with the capabilities the user described; it does not claim to copy or inspect an external project's source. The original request document and historical decisions are preserved, and stage limitations are not silently rewritten into capabilities we always had.

## Decisions

1. **The new default engine is `dag`; `action_loop` is kept.** `Settings.agent_engine` defaults to dag; runs persist their actual engine; an API/worker engine mismatch blocks instead of re-running old tasks on another engine. Old data keeps old-engine semantics; no fabricated DAG records are backfilled. In live the old engine uses the action loop; in scripted it keeps the fixed pipeline.

2. **Two-layer graph, not a general autonomous platform.** LangGraph owns `plan/execute/review/publish` and checkpoints; the dedicated `DagExecutor` handles the read-only tool allowlist, plan validation, bounded JSON Ref, layered topological concurrency, and failure propagation. The model cannot add tool permissions or budget. Invalid/incomplete plans may explicitly fall back to a safe template; the template is not called a model planning success, and data mode never silently switches on failure.

3. **Reuse is a conservative dependency closure.** Only successful, read-only, cache-allowed, unexpired steps are reusable, after checking owner/session/market/currency/mode/source/authorization scope, step definition, arguments, tool version, TTL, and dependency fingerprints. Every direct dependency must actually be reused in this round; if an upstream re-runs, even with identical output, descendants re-run. The compare node always recomputes; copied evidence keeps its original collected time. Live caching is off by default, and source-storage permission remains an independent gate.

4. **A shared ledger controls budget, not model self-discipline.** Defaults: at most 3 reviews, 2 replans, 12 external tool attempts, 4 model requests, and concurrency 3; 15 seconds per tool and a 120-second total active deadline. The reference is 3/2/8; this implementation chose 3/2/12: after one search and up to six details, room remains for bounded retry/top-up, matching the original development target of 12. Retries count too, and the caps constrain each other, so runs may stop earlier.

5. **Rules are the fact boundary; model audit is supplementary.** The EvidenceStore provides a bounded projection with scope and trimming notes; rules run before and after model audit. Receipts distinguish `llm_and_rules` from `rules_fallback`; after a stop decision no further model audit is requested. Explicit rejection, reference mismatch, or rule failure must not be packaged as a pass. XHS is separate untrusted subjective experience and never enters price/spec hard-constraint facts.

6. **Cross-session memory only stores user-confirmed soft preferences.** `PreferenceStore` is isolated by server-side owner/category and accepts only three enum ordering preferences; the public API is laptop only, storing no free text, budget, or personal profile. Save, apply, and delete are separate explicit actions; reading never changes the current hard constraints automatically. Revision-conditional writes and delete tombstones prevent old requests from restoring content.

7. **Preferences default to separate SQLite, MySQL optional.** The original first-version principle was not to maintain two business databases; this change only gives the new preference store an explicit MySQL option, without migrating the business database or LangGraph checkpoints, and without auto-detecting/starting a remote service. The default lowers local prerequisites; real MySQL acceptance is left as separate work, and offline dialect/lazy-connection tests are not counted as passing. Config and init details in `docs/preferences.md`.

## Trade-offs and consequences

- Keeping the old engine helps compatibility and comparing historical behavior, at the cost of maintaining two paths. Switching engines requires explicit config and API/worker consistency; historical acceptance identities cannot be rewritten on that basis.
- Layer barriers and conservative invalidation may reuse fewer results in exchange for explainable dependency safety; no unmeasured speedup or cost-reduction ratio is used to justify decisions. The fixture's 7→0 only proves one specific modification scenario.
- Database, checkpoints, evidence, and execution records each have their own role. Critical writes re-check current execution ownership and revision; late results are not accepted after cancel, but already received platform reads cannot be guaranteed withdrawn.
- Caps are resource protection, not a guarantee of finishing research or reaching every round. The model budget may run out before the replan cap; partial evidence and an honest stop are preferable to an unsupported recommendation.
- This round's live model produced a Ref plan and read Shop evidence, but some details failed, compare hit dependency failure, existing evidence was all unknown, and the Reviewer explicitly stopped. Rule verification valid is not LLM audit passing: `model_not_requested` left the strict `answer_audit` check failed, so the business run is partial and the acceptance receipt is failed. The failed receipt is kept; remaining quota is not a reason to keep calling, nor should the safety stop boundary be broken to fill acceptance coverage.
- Preference tombstones keep versions; they are not physical erasure of disk, logs, or backups. Owner fields and isolation tests are not multi-user authentication.

## Not addressed yet

- Chat supports hard-constraint extraction (budget, purpose, minimum RAM/storage, condition, brand preferences and exclusions; live model extraction + rule fallback), but is still not a complete multi-turn natural-language system with confirmation steps; the structured form remains the editable entry point, and the form does not carry chat-extracted brand fields.
- After expired authorization or clarification, a new revision / new run must be submitted explicitly, with an independent budget; same-run resume does not exist yet. Worker crash recovery is implemented (re-queue and resume from checkpoint, up to 3 times per task, then `failed`), but is not the full M3 fault matrix.
- eBay, JD, XHS authorization/config blockers must be solved separately; the live Shop source is US/USD only (`SHOP_US`), with no cross-market mixed-currency ranking, automatic FX, or landed-price guarantee.
- No multi-user login, public production deployment, auto-shopping, or real MySQL integration guarantee is provided. The new live run does not mean all three stages, live-source replanning, or reuse effects are verified; old-engine receipts or offline mocks cannot fill those gaps.

## Checkable basis

- Implementation: `backend/src/worthpilot/dag.py`, `dag_agent.py`, `pipeline.py`, `persistence.py`, `evidence_store.py`, `preferences.py`, `preference_api.py`, `config.py`.
- Offline assertions: `backend/tests/test_dag.py`, `test_dag_pipeline.py`, `test_dag_security_integration.py`, `test_evidence_store.py`, `test_preferences.py`; frontend execution/preference tests and `frontend/tests/e2e/workbench.spec.ts`.
- Topic docs: `docs/dag-executor.md`, `docs/evidence-store.md`, `docs/preferences.md`, `docs/feature-parity.md`, `docs/core-walkthrough.md`. This change only adds docs; no real model/API calls were made and no performance or business-scale numbers were added.
