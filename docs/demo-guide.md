# Reproducible demo script

All steps use **synthetic products + scripted rules** by default. This is the real app and tools running; it is not a live integration with external platforms.

## 1. Normal shopping

1. Start the API, worker, and frontend per the README; open `http://127.0.0.1:5173`.
2. Confirm the top bar shows demo and scripted; click "Try a demo request". The user explicitly sees US market / USD, list price 1000, new, 16 GB / 512 GB.
3. Submit and watch queued → running → partial. The default report is partial because one config field is unknown, not because tools did not run.
4. Main candidates are Aurora 16 and Pine 32; Aurora 8 has insufficient RAM/storage, Orbit is used, Summit is over budget, Mist has insufficient evidence.
5. Click an evidence item to check synthetic, item/variant IDs, actual read time, and field source. demo does not provide links to real products.

Checkable metric: the default normal task makes 1 search + 6 details = 7 tool attempts, 0 actual model calls, and 6 evidence items. These are execution counts for this fixture scenario, not an efficiency-improvement metric.

## 2. Change a condition

Change RAM to 32 GB, keep the other conditions, and submit a new revision. Only Pine 32 remains as a main candidate. The historical v1 report is still viewable; the current report is bound to v2.

**M1 reruns the full 4 steps, re-collects 6 evidence items, and spends a new budget of 7 tool attempts. No partial replanning or cache hit is claimed.** The original M2 "only re-fetch affected steps" is left for later.

## 3. Insufficient evidence and no qualified candidates

- With the demo request, switch the budget basis to "Total cost". Aurora tax is unknown, Pine shipping and tax are unknown, so neither can be claimed to fit the landed-total budget; there are no main candidates.
- Or set the list-price budget to 400; every known quote is over budget. The program shows no recommendation and does not raise the budget, accept used items, or drop hard constraints on its own.
- With no market/currency selected the form prompts for clarification; an API structured request missing a key field is saved as `waiting_for_input` and starts no tools. After supplying it, a new revision is submitted — this is not pretending to resume from the original pause point.

## 4. Source failure and partial results

Stop the API and worker, set `WP_DEMO_SCENARIO=source_failure` in the same config for both, restart, and create a new session. The page clearly shows the fault-injection scenario. Search is attempted twice and fails; downstream does not fake success, and no comparison or report is produced.

Switch to `partial`: the Pine detail fails with bounded retries, and the other 5 evidence items form a partial report with a source-error explanation. Switch to `empty`: real execution handles an empty catalog result, reports no candidates, and fabricates no products. Switch to `stale`: evidence collection time is moved back two hours, freshness is unknown, and it cannot enter recommendations.

Fault injection applies to demo only. live failures do not read fixtures. Without real credentials you can use `WP_DATA_MODE=live` or `WP_MODEL_MODE=live` to demo configuration blocking, without enabling call permission; submission results in blocked and does not automatically fall back to demo mode.

## 5. Cancel and interrupt

Cancel: start only the API/frontend, not the worker; submit and get queued, then click "Cancel run". Start the worker afterwards; a cancelled task cannot be claimed. Cancelling while running also blocks further tools and report publishing, but M1 does not guarantee withdrawing read-only requests already sent.

Resume boundary: closing the browser does not cancel the task; the worker keeps running. Reopen the page and select the historical session to read the persisted report.

If the worker is interrupted while a task is running, the next start re-queues that task immediately after acquiring the exclusive lock and resumes from the checkpoint (completed steps are not rerun and the budget is not reset); the same task auto-resumes at most 3 times, and if it keeps getting interrupted it is marked `failed` (`worker_interrupted`), requiring an explicit new revision. Normal fixtures finish quickly, so interrupts may not be reliably reproducible by hand; the behavior is verified independently in repository and worker integration tests.

## 6. Optional live connection verification (not run this time)

Only after the user has completed server-side configuration, authorization, and possibly paid-call confirmation can this be explicitly run:

```bash
WP_RUN_LIVE_TESTS=1 backend/.venv/bin/pytest -q backend/tests/test_live.py
```

By default these two tests are skipped. When configuration gates are not satisfied they stay skipped / blocked and must not be recorded as passed. The model smoke test uses demo evidence; model connectivity does not mean the products are real; the eBay smoke test must actually complete a search and one detail. Record the environment, model name, time, real failure reason, and possible cost, but never token values.
