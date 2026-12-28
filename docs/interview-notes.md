# Interview notes and checkable statements

Checked 2026-12-23. Use the following material only for work you actually did and can explain; do not present AI-assisted output, team work, or reference projects as your own independent results. The new DAG has had one real run, but only part of the chain was verified and strict acceptance did not fully pass; the basis is `.data/dag-live-acceptance/receipt.json`, with numbers in `docs/testing.md`; do not substitute the old `action_loop` receipt.

## One-minute project intro

WorthPilot is a local single-user, read-only laptop shopping decision workbench; it does not auto-order. The user confirms market, currency, and hard constraints via a structured form; an outer LangGraph manages planning, execution, review, and publishing, and an inner validated DAG executes. Tool evidence is persisted first, then compared deterministically against constraints; the model cannot infer specs from titles or loosen the budget. When requirements change, search/details within scope and validity may be reused while affected steps rerun; long-term soft preferences are saved only with explicit consent and applied explicitly.

## Resume-ready factual bullets

- Implemented a restricted dynamic DAG and JSON Ref: tool allowlist, second-pass argument validation, cycle/dependency checks, layered bounded concurrency, and dependency-failure propagation.
- Designed Reviewer partial replanning and persisted result reuse, controlling invalidation with scope, tool version, arguments, TTL, and dependency closure; comparison always recomputes for the current request.
- Built a shared call budget, revision/execution-ownership guards, and an evidence-verification chain that distinguishes rule fallback from model audit and avoids packaging failures or stale results as success.
- Implemented explicit cross-session soft preference management: server-side owner/category isolation, optimistic concurrency, and delete tombstones; SQLite by default, MySQL optional and not tested live.

Do not attach unmeasured QPS, cost-reduction ratios, accuracy, user counts, production availability, or business returns. Do not describe these as an unbounded autonomous Agent, a complete recovery system, or a shipped multi-tenant platform.

## Common follow-ups

### Why a two-layer graph rather than a fixed flow?

The outer layer controls rounds, stopping, and publishing; the inner layer expresses tool dependencies and independent branches from this round's plan. Separating the two keeps scheduling, permissions, or budget out of the model's hands. scripted and invalid-plan fallback still use a template, but its origin must be labelled; a template demo cannot pass as dynamic model planning. Corresponds to `backend/src/worthpilot/dag_agent.py`, `dag.py`.

### Why can't reuse compare only arguments or output?

The same arguments may be in a different owner, session, market, currency, authorization, or demo/live scope. Identical output does not prove dependencies are still reusable. Only successful, read-only, cache-allowed, unexpired nodes may hit, and all dependencies must actually be reused this round; if an upstream reruns, affected descendants rerun. TTL is not renewed on a hit, and fingerprints are not permission credentials. Product caching is per session; what is saved across sessions is enum preferences.

### How to prove partial replanning is not a full rerun?

Show the partial top-up for a temporarily failed detail in `backend/tests/test_dag_pipeline.py`, and the persisted-reuse assertion after changing the minimum RAM; the workbench shows real step records and reasons. In the offline demo/scripted fixture the first tool attempts are 7 and 0 after changing RAM; comparison still recomputes and model calls are 0. **7→0 is only that fixture case**, not an online cost-reduction ratio, general hit rate, or model-efficiency measurement. Real sources disable caching by default, so the result cannot be extrapolated.

### Why is the loop necessarily bounded?

Server limits default to 3 reviews, 2 replans, and 12 external tool attempts, which deliberately differs from the reference 3/2/8; there are also default 4 model requests, concurrency 3, and timeouts. `Repository.reserve` reserves atomically, and retries consume the same budget too. No progress, repeated failures, or exhausted quota may stop earlier — it does not promise to use all rounds; after a stop no further model audit is appended.

### Does one more LLM check prove the recommendation is real?

No. The model sees only an evidence projection with trimming notes; deterministic validation runs both before and after the model. Price/currency/links must match the original evidence, and hard-constraint failures cannot be overridden by the model. Allowed model-unavailable cases are labelled `rules_fallback`; explicit model rejection or reference mismatch is refused. This audit also does not vouch for merchant marketing copy or XHS untrusted subjective experiences. Corresponds to `evidence_store.py`, `verification.py`.

### With a database and checkpoint, is recovery supported?

Not completely. Revision, claim token, and transactions prevent late writes after cancel or requirement changes; persisted records allow review and safe reuse, but there is still no same-run authorization resume and no automatic crash recovery. After authorization/clarification a new revision and new run with an independent budget must be submitted; requests already delivered to a platform are not guaranteed withdrawn.

### Did live acceptance fully pass?

No. The new version did generate a model Ref plan and read Shop evidence, but some details failed and all existing evidence is `unknown`; the model Reviewer explicitly stopped with no recommendation. The business run is `partial`, the final rule verification is `valid`, but no LLM answer audit was performed (`model_not_requested`). Strict acceptance passed 7/8 items, `answer_audit` failed, and the receipt is `failed`. Keep that result and explain the safety stop and uncovered parts rather than turning it green or blindly rerunning with remaining quota; do not claim all three real stages were verified.

### Why not just copy MySQL and a multi-user design?

The current goal is local single-user; a separate SQLite by default lowers deployment prerequisites. The preference store supports an explicit MySQL URL, but only has offline contract/dialect coverage and no real-instance acceptance. owner/category isolation does not equal authentication. Preferences are not inferred from chat, do not store temporary budgets, and GET does not apply automatically; deletion keeps a versioned tombstone so old writes cannot restore it, and physical backup erasure is not promised.

## Demo and boundary answers

1. Show the actual data/model/engine labels first, then the persisted plan, Ref, reuse reasons, and audit method; do not show fabricated chain-of-thought.
2. Clearly say the offline example is a synthetic fixture; after changing RAM check the report and collection time, not just whether the UI shows green.
3. Show explicit save/apply/delete preference actions and explain they do not auto-start shopping tasks or override hard constraints.
4. Answer source status: the Shop live path is US/USD only; the new DAG was live-tested but strict acceptance did not fully pass, and the old receipt is independent; eBay, JD, XHS each have permission blockers, and MySQL has not been tested live.
5. Volunteer: the current entry is a structured form, not full natural-language multi-turn chat; no auto-trading, multi-user auth, same-run resume, or cross-market mixed-currency comparison. Check `docs/testing.md` for test scope and do not invent unexecuted results.

Further reading: `docs/feature-parity.md`, `docs/core-walkthrough.md`, `docs/decisions/0003-dag-and-memory.md`. This round only checks local code and docs; no real model/API calls.
