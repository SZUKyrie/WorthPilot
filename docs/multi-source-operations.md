# Multi-source workbench: current real status and startup prerequisites

Date: 2026-12-23. Model permission and shopping-platform permission are two different things; **never send the Wanqing token to e-commerce or MCP services**.

The default engine is now `dag`. The live model + Shop receipt on this page only covers the historical `action_loop` and cannot count as new-DAG acceptance; for the new code, tests, and remaining boundaries see `architecture.md` and `testing.md`. Live source caching is off by default.

| Source | Role and market | Verified this time | External prerequisites |
| --- | --- | --- | --- |
| Shop official catalog | One of the main product sources, SHOP_US / USD | Live model + products + API + worker + report accepted; has a partial source error and unknown specs | Anonymous read-only API, explicit network permission |
| eBay Browse | Optional product source, EBAY_US / USD | Adapter contract regression passes, no live business integration | Independent OAuth token, matching environment, access/storage permission |
| JD Union | Experimental product source, JD_CN / CNY | Official protocol adapter and contract tests pass, **blocked / no live integration** | goods.query permission, independent sceneId=2 permission, app key / secret, storage permission |
| Xiaohongshu MCP | Public subjective experience, not a price/spec source | Fixed-version third-party MCP read-only protocol and contract tests pass, **blocked / no live integration** | User-controlled, logged-in compatible service, access/excerpt-storage permission, optional service auth token |

## Core that runs directly now

The local `.env` selects live/live + Shop and points to `.data/live-acceptance`, which keeps the live acceptance session. Run in three terminals:

```bash
bash scripts/dev.sh api
bash scripts/dev.sh worker
bash scripts/dev.sh frontend
```

The workbench is at `http://127.0.0.1:5173`. Open the existing acceptance session to view the live report without making new model calls. Historical quotes older than 15 minutes are explicitly marked expired. Only re-submitting fetches live prices again and makes up to 4 model requests; the gateway bills the cost and the app does not invent amounts.

## JD experimental path

Only after the platform actually grants the required permissions, configure locally in `.env` (do not send values to chat):

```dotenv
WP_JD_ENDPOINT=https://api.jd.com/routerjson
JD_APP_KEY=<fill locally>
JD_APP_SECRET=<fill locally>
WP_ALLOW_JD_CALLS=true
WP_JD_ACCESS_APPROVED=true
WP_JD_SCENE2_APPROVED=true
WP_JD_STORAGE_APPROVED=true
```

These boolean flags are only operator confirmations; they do not automatically apply for permission from JD. Restart the API and worker, then explicitly select `JD_CN` / `CNY` in the UI. A USD budget or Shop quotes must not be mixed into that comparison.

The current API can only conservatively prove the main-site SKU link and list price, not RAM, disk, new condition, etc. Even a successful live query may leave all candidates "unknown" with no recommendation; the model does not guess specs. Official field changes and handling of the deprecated skuId are in `jd-integration.md`.

## Xiaohongshu experience supplement

This project does not auto-install or start third-party MCP, does not obtain QR codes, does not read other projects' cookies, and does not log in on the user's behalf. The user first independently provides a reviewed, allowed, logged-in service for public content; e.g. a local compatible service might be at `http://127.0.0.1:18060/mcp` — **this is only a config example and does not mean the service exists**.

```dotenv
WP_XHS_MCP_URL=http://127.0.0.1:18060/mcp
WP_ALLOW_XHS_CALLS=true
WP_XHS_ACCESS_APPROVED=true
WP_XHS_STORAGE_APPROVED=true
```

If your own MCP gateway needs authentication, also set `XHS_MCP_TOKEN` locally; this is a service Bearer token, not a Xiaohongshu cookie, and certainly not a model token.

In the UI, tick the experience supplement and enter confirmed brand/model match terms, e.g. `联想` (Lenovo), `ThinkBook 14 G6`. Only up to two short excerpts from matching public notes are stored, labelled as the author's subjective claim matched by model keyword, not claiming the same SKU. Risk topics are tagged only from literal keywords in the excerpt and do not judge quality automatically.

Original note links do not carry `xsec_token` or service tokens; the platform may require the user to log in in their own browser, and anonymous direct opening is not guaranteed.

This stage runs after the model has finished product comparison and does not modify prices, hard constraints, or the completed model recommendation; no further model call generates an unverified review summary. Missing notes, not logged in, rate limiting, incompatible protocol, or insufficient budget are all shown explicitly; it never says "no risk".

Protocol handshake, login check, search, and details all count toward the shared 12 tool-attempt budget. The first time, up to two notes normally need 7 HTTP calls; with more product top-ups or retries there may not be enough budget, and the report says the experience was not completed rather than quietly raising the cap.

## Retention and acceptance

For live Shop / JD runs and live runs with the experience supplement enabled, terminated reports, evidence, and checkpoints are cleaned by the API on startup / the worker once last-updated is over 24 hours. The UI can actively clear a session. Manual diagnostic receipts, screenshots, or backups are not auto-deleted; secure disk erase is not guaranteed.

The Shop end-to-end receipt is `.data/live-acceptance/receipt.json`, and the live UI read-only check screenshot is `.data/live-acceptance/live-workbench.png`. JD, Xiaohongshu, and eBay do not share that acceptance status: each must be verified separately after its own external prerequisites are met, and these sources cannot currently be claimed to have fetched live data.
