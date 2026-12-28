# Live catalog and bounded Agent

Date: 2026-12-23. "Live" here only refers to actual network results; it does not mean all of M2/M3 is complete.

**Version note**: The action loop and 4 model-call acceptance below are the historical `action_loop` engine. The current default `dag` implements Ref, concurrency, partial replanning, and reuse; the new separate acceptance has a real model generate a Ref plan and read Shop, but only part of the chain was verified and strict acceptance did not fully pass. The old receipt cannot be reused as proof for the new version. See `testing.md` for the new receipt, quota, and test incidents. `scripts/live-acceptance.py` explicitly pins the old engine, and its original authorization ledger is exhausted; the new script is `scripts/dag-live-acceptance.py`, and this batch's authorization has also been conservatively sealed — do not rerun or clear the ledger.

## Implementation

- `backend/src/worthpilot/shop.py` calls the fixed `https://mcp.shop.com/`, exposing only `search_catalog` / `get_product`; it does not load cart, payment, or checkout tools and does not scrape merchant pages.
- Shop anonymous queries need no token. The explicit US market `SHOP_US` / `USD` is not a Chinese e-commerce platform and does not mean it can ship to China.
- Each search returns at most 6 products; each product checks at most the first 12 returned variants, picking **one** concrete SKU by availability, spec completeness, and price order; no cross-variant field stitching. The model may choose at most 4 products to read each time.
- USD minor units use Decimal divided by 100; only explicit labelled capacities in the concrete variant's spec options or description are used. Titles and the full product option set are not concrete config evidence. Conflicting fields stay unknown. Merchant claims are not independent reviews.
- Links must be the merchant's returned HTTPS product path with a matching variant parameter, tracking parameters stripped. Product links are never used for server-side scraping.
- The Agent loops in LangGraph: model plans structured actions → local boundary validation → tool evidence gathering / Decimal hard-constraint checks → model observes results and chooses a top-up or stop. The model may not generate product facts or modify hard constraints. Final recommendation IDs and evidence references must exactly match the passed comparison results.
- At most 4 model calls per run, at most 1024 tokens per output, SDK zero retries; at most 12 data-tool attempts (including bounded network retries), 120 seconds overall. Actual token usage is written to persisted events; cost is unknown and not guessed from tokens.
- On mid-run model failure, saved evidence is kept but no scripted recommendation is published; config, data, or model failures never switch back to demo.
- The model uses separate Responses requests to send bounded observation data, `store=false`; no reliance on `previous_response_id` or native `function_call_output`. This is not calling the Codex CLI and does not share the current chat history.

## Gateway config and authorization

The local `.env` has selected live/live + Shop; `WP_CODEX_CONFIG` explicitly points to the locally selected Codex TOML. Only the selected provider, base URL, deployment ID, Responses protocol, and credential **env var name** are read; other configs are not scanned, auth files are not read, and tokens are not copied into the project.

After the earlier 4 protocol probes, the user approved one more full acceptance of at most 4 requests. That acceptance successfully ran real API submission, a separate worker, the Responses Agent, and the Shop catalog, and saved a receipt. The local `.env` now sets `WP_ALLOW_MODEL_CALLS=true` with the data directory pointing at `.data/live-acceptance`, making the acceptance report easy to view directly. New UI submissions create new model requests and are not part of the 4-request budget already consumed in the completed test.

After the operator separately confirms new requests are allowed, set in both the API and worker terminals:

```bash
export WP_ALLOW_MODEL_CALLS=true
bash scripts/dev.sh api
```

Set the same in another terminal and start `bash scripts/dev.sh worker`, then `bash scripts/dev.sh frontend` in a third. The switch can also be set explicitly in local `.env`; each new run has an independent budget and **is not a project-wide cumulative paid cap**. Credentials must already exist in the launching process's environment; users are not asked to paste them into chat or code. If credentials are missing in a separate terminal, capabilities shows blocked.

To verify only the live product catalog without model calls:

```bash
backend/.venv/bin/python scripts/shop-smoke.py
```

## Actual verification record

- `.data/gateway-probe.json`: 4 real Responses requests. Text, strict schema, and tool choice succeeded; tool result return got HTTP 400, cause unknown. The first three gateway-reported total tokens were 30 / 70 / 166; usage for the failed request is unknown.
- `.data/shop-smoke.json`: 3 catalog calls actually run; search returned 6 products, details read concrete SKUs for 2 products, result passed, model calls **0**. Only bounded facts and spec excerpts are stored, no raw long merchant descriptions.
- Live results show concrete SKUs, merchant, list price, availability, and source links; products lacking explicit RAM evidence stay unknown instead of being filled in from titles as 16GB.
- Automated tests for Responses SDK request construction, observation loop, out-of-bounds actions, injection boundaries, merchant links, unknown cost, etc. use **MockTransport / synthetic actions**, not a live model report.
- **The full live loop was actually verified**: `.data/live-acceptance/receipt.json` records API → separate worker → 4 real model calls → 8 actual tool attempts → persisted report; gateway-reported total tokens 12514, cost unknown. Report status `partial`: of 4 product evidence items, 2 passed and 2 have unknown specs; a source error is explicitly listed in the limitations. Source failures were not turned into simulated results.
- The acceptance script `scripts/live-acceptance.py --allow-model-requests 4` counts cumulative authorization for that acceptance; running again after the budget is spent is refused and does not auto-add model calls. Acceptance database, events, checkpoints, and report stay in `.data/live-acceptance`. The receipt is not an endorsement of any merchant or low-price authenticity.

## Data and privacy boundaries

Locally only a small amount of facts and spec excerpts for selected SKUs are stored; offers are valid 15 minutes. For live Shop / JD runs and live runs with experience supplements enabled, reports, evidence, and checkpoints are cleaned by the API on startup and by the worker every minute once last-updated is over 24 hours and the run has terminated. The UI's "Delete research" deletes that session immediately. Offline backups and manual diagnostic receipts are not affected by background cleanup; users should delete files like `.data/shop-smoke.json` as needed; secure disk erase is not guaranteed.

Public anonymous read capability does not automatically equal long-term caching, redistribution, or commercial-use permission. This implementation is local, short-term, read-only research; it does not claim to have long-term database republication rights. Formal commercialization, multi-user, or long-term retention still requires checking the relevant terms.

Sent to the model: structured requirements, candidates, and verification evidence; never tokens or raw merchant HTML. LangSmith tracing is not enabled and databases are not uploaded. The user's purpose text is sent to the configured gateway; do not enter sensitive information.

## Still incomplete

No second independent spec source; weight, battery, performance, or merchant reliability are not proven. Shipping, tax, and other fees are unknown, so the current catalog usually cannot satisfy the "all costs confirmed" recommendation basis. A new requirement creating a new revision triggers a full rerun. Model hard-constraint extraction for the shopping chat has been verified in offline tests with a MockTransport substitute, but no separate live model extraction acceptance was done; live Shop details do not return a brand field, so brand constraints are recorded as unknown when brand evidence is missing.

JD and Xiaohongshu protocol and authorization boundaries are in `jd-integration.md` and `xiaohongshu-integration.md` respectively. The UI supports independent market selection for Shop / eBay / JD and a Xiaohongshu experience switch; a successful Shop live test does not mark other sources as integrated. JD / eBay credentials and a logged-in Xiaohongshu MCP are independent external prerequisites and cannot reuse the model gateway token.

## Official references

- `https://shopify.dev/docs/agents/shop-mcp.md`
- `https://shop.dev/docs/quickstart`
- `https://shop.dev/docs/tools.md`
- `https://shop.dev/docs/search.md`
- `https://developers.openai.com/api/docs/guides/structured-outputs`

Local investigation copies of public Shop docs are in `.tools/references/`; code uses protocol version `2026-07-28`. If the service changes its contract, tests and real requests should fail and expose the boundary, not let the model guess the interface.
