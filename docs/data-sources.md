# Data sources, permissions, and truthfulness

Checked **2026-12-23**. Reading an official page ≠ an authorized app ≠ a live API integration.

## Capability matrix

| Source | Implemented | Permission and runtime prerequisites | Live integration |
| --- | --- | --- | --- |
| synthetic_catalog | Search, per-item details, evidence, fault injection | No network, no credentials; 6 self-authored CC0 fixtures | N/A; a local read is what actually runs |
| eBay Browse | Fixed-domain HTTP, search / getItem, normalization, limits, error classification, contract tests | App access token for the right environment, required scopes, access approval, data-storage confirmation, explicit enablement | **blocked / not_verified**; no real API request has been sent |
| Second spec source | Not implemented | Authorization and concrete material not provided yet | Not connected; multi-source is not claimed |
| Shop MCP | Official anonymous catalog search_catalog / get_product, concrete SKU and spec evidence, deterministic verification | Explicitly enable read-only calls; US / USD only for now | **Search and SKU detail live-tested**; see `live-integration.md` |
| JD Union (JD_CN) | Official signing, sceneId=2 exact SKU query, CNY list price, specs left unknown | App and scene-specific permissions, credentials, storage confirmation | **blocked / not live-tested**; 64 offline adapter contract tests pass |
| Best Buy Products API | Developer key, search + exact SKU detail, structured `details` specs, USD list price | Developer key, access and storage confirmation, explicit enablement | **blocked / not live-tested**; offline adapter contract tests pass |
| Pinduoduo DDK (experimental) | Official MD5 signing, goods.search + goods.detail (goods_sign), fen→yuan CNY list price | Duoduo Jinbao client_id / secret, access and storage confirmation, explicit enablement | **blocked / not live-tested**; offline adapter contract tests pass |
| Taobao Union (experimental) | Official MD5 signing, material.optional + item.info.get, CNY zk_final_price | app_key / app_secret / adzone_id, access and storage confirmation, explicit enablement | **blocked / not live-tested**; offline adapter contract tests pass |
| Xiaohongshu MCP | Read-only login check, public note search / short excerpts, privacy filtering; never affects product hard constraints | A user-controlled, logged-in compatible MCP, confirmation to access and store short excerpts | **blocked / not live-tested**; 65 offline adapter contract tests pass |
| Wanqing Responses (model, not a product source) | Strict structured actions, LangGraph observation loop, scope validation, token usage events | Explicit config path / credential env var, cost permission | New structured-action Agent + Shop live-verified: 4 model calls / 8 tool calls, partial report; the earlier native tool-call path (HTTP 400) is not used |

Early investigation only checked OpenAI/eBay environment variables and therefore missed the existing Wanqing gateway. Later, 4 authorized probes were run using credentials referenced by explicit configuration; no credentials were output or copied. eBay tokens are still not provided. We did not register an app, apply for permissions, or confirm terms on the user's behalf. Shop's fields, short retention, and live-test boundaries are defined in `live-integration.md`.

## Conservative normalization for new sources

- **Best Buy Products API** (`BESTBUY_US` / USD): only `salePrice` as list price; a non-empty `priceRestriction` (MAP/ICR) makes the price unverifiable and returns `evidence_insufficient`. RAM / storage are read from structured `details` first and fall back to the product name only when missing; conflicting values stay unknown.
- **Pinduoduo DDK** (`PDD_CN` / CNY, experimental): price uses `min_group_price` (fen) converted to yuan, with no discount or subsidy subtracted. Identity uses `goods_sign`, and detail must match exactly. Titles are hints only; RAM / storage come only from explicit labels (e.g. `16GB内存`, `512GB固态`) or an explicit `16G+512G` combination; conflicting values stay unknown.
- **Taobao Union** (`TAOBAO_CN` / CNY, experimental): price uses `zk_final_price`, with no coupons subtracted. Identity is the numeric `num_iid`; detail must match exactly. Spec reading rules match Pinduoduo.
- All three reuse the same pre-call gate (explicit call allowance, access confirmation, storage confirmation, complete credentials); plaintext credentials never appear in public output, evidence, or logs; response size, JSON depth, redirects, and error text follow the existing bounds. Not yet live-tested; status is blocked / not_verified.

## eBay official basis

- Buy API access requirements: `https://developer.ebay.com/api-docs/buy/buy-requirements.html`. Production access is governed by application, business eligibility, agreements, and review — we do not promise that a developer account grants production access; the actual process for an app follows the platform's decision for that app.
- Browse overview: `https://developer.ebay.com/api-docs/buy/browse/basics/overview.html`.
- Official OpenAPI: `https://developer.ebay.com/api-docs/master/buy/browse/openapi/3/buy_browse_v1_oas3.json`, checked at `openapi=3.0.0`, API `v1.20.4`; we explicitly verified `GET /item_summary/search`, `GET /item/{item_id}`, `X-EBAY-C-MARKETPLACE-ID`, `https://api.ebay.com/oauth/api_scope`, `itemSummaries`, `localizedAspects`, `itemWebUrl`, etc.
- Method pages: `https://developer.ebay.com/api-docs/buy/browse/resources/item_summary/methods/search.html` and `https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/getItem.html`. Paths without `.html` returned 403 in this environment, so the method contract was cross-checked against the downloadable official OpenAPI rather than treating the failed page as an API test.
- Marketplace support: `https://developer.ebay.com/api-docs/buy/ref-marketplace-supported.html`; M1 implements only the US Browse scope in the table and does not treat the Chinese UI as the China market or RMB.
- Rate-limit entry: `https://developer.ebay.com/develop/api/buy/api_call_limits`. Platform limits are confirmed per app and method; the local 12 attempts / 6 items per page are this project's safety caps, not a granted platform quota. 429 is classified explicitly and follows a parseable Retry-After without bypassing limits.
- API License Agreement page: `https://developer.ebay.com/join/api-license-agreement`. We have no data-storage permission for the current app and have not completed a full legal-terms review, so the storage permission stays blocked; we do not claim caching or permanent storage complies with all terms.

## Implementation scope and conservative normalization

- Request is fixed to `q=laptop`, `buyingOptions:{FIXED_PRICE}`, at most 6 items per page; we do not promise coverage of all laptops or the best deal on the market.
- Search returns only IDs that later details are allowed to access. Detail must match itemId and be a fixed-price listing; variant IDs keep their concrete identity or become null when unobtainable. CPU, RAM, storage, battery, weight, and performance are never guessed from titles.
- RAM / SSD / hard-drive capacity are read only from explicit `localizedAspects` name/value pairs; compound or ambiguous specs stay unknown; TB conversion explicitly uses decimal 1000 GB. No cross-source model merging.
- Condition maps only explicitly recognized IDs; anything else is unknown. The model never treats used as new.
- M1 has no ship-to location or tax context, so **live shipping, tax, and other fees all stay unknown**; shippingOptions estimates are not treated as a valid landed price for the user. Stock, deliverability, and purchasability are not guaranteed; the original item page is the place to check later.
- `market` is the sale-market context explicitly requested this time; seller location is not inferred. Currency comes from the real field; non-USD offers cannot pass this task's currency constraint or join cross-currency ranking.
- Errors never store vendor raw exception text, request headers, or tokens. No unauthorized scraping, login bypass, anti-bot evasion, or arbitrary URL access is used.

## Storage and cleanup

demo allows locally keeping synthetic facts and task history. live is blocked by default for lack of `WP_EBAY_STORAGE_APPROVED`; the operator must first confirm the current permission allows storing this app's minimal facts and copies, and set a cleanup period that fits the permission. If that cannot be confirmed, live must stay disabled.

After approval only normalized identity, public specs, offer metadata, necessary links, timestamps, and fact summaries are stored; **no full HTTP responses, seller descriptions, user reviews, cookies, or credentials**. LangGraph checkpoints also contain a limited fact view and are therefore covered by the same retention and backup constraints as the business database.

The 15-minute evidence validity is not a retention period; there is no background job that deletes data per platform authorization deadlines yet. Local history is kept until the user explicitly clears it, which applies to demo only. For live, if the authorization requires automatic TTL deletion and manual cleanup is insufficient, we must keep blocking until such a policy is implemented. Clearing / backup: see `docs/operations.md`.

## Verification results that must not be conflated

eBay responses and OpenAI returns in tests are all constructed by test code and explicitly named synthetic / contract-test; nothing has measured production/sandbox search, detail, config coverage, token usage, or paid cost. When the app is fully configured it shows only configured / not_verified; only when the current task actually receives a model result is a `model_succeeded` event recorded. Demo items must never be described as live products on this basis.
