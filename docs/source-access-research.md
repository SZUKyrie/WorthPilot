# Product evidence and platform-access research

Check date: 2026-12-23. Scope: official public docs, official public doc JSON, official public frontend entries, the original third-party MCP author's source, plus WorthPilot's local implementation and existing live receipts. Did not log in to platforms, register apps, read account credentials, call product business APIs or paid models; the only code-behavior verification is offline synthetic URLs passed through existing pure parsing functions.

## Conclusions and evidence levels

- Shop anonymous search/details need no API key; current blockers cannot be lumped together as "missing credentials". [S1]
- Local Shop parsing, variant selection, link preservation, and offer validity have things that need fixing. A code fact disagreeing with the official contract does not mean the specific cause of each past failed response has been located.
- JD Union has a big-field spec API; currently only search/price re-query is implemented, so adding credentials will not automatically fill in specs. [J1][J2]
- eBay app credentials, short-lived tokens, and production access approval are different layers; do not treat Sandbox success as real-market success. [E1][E2]
- A third-party Xiaohongshu MCP's login state is not official platform-wide content API authorization. No explicit interface/permission covering arbitrary note reads for this project was found in public official material; this cannot be used to assert such cooperation does not exist. [X1][X2]

"Verified" means docs or code explicitly support it; "suggested" means a design to implement; "unconfirmed" means it needs an account console, platform reply, or new authorization test. Public docs cannot prove an account has been approved.

## Shop: fix implementation first, no key application needed first

Official Shopify pages explicitly point Shop MCP to `https://mcp.shop.com/`, with full docs at `shop.dev`; this is not the Shopify single-store Admin API. Search, lookup, and details need no account. [S1][S2]

| Verified issue | Current location | Direction (not yet implemented) |
| --- | --- | --- |
| Only reads text content, does not consume structured results first | `backend/src/worthpilot/shop.py:208` | Parse `structuredContent`, text only for compatibility; distinguish tool errors from field parse failures. [S3] |
| Links only allow a fixed path, force a variant param, and drop other params when rebuilding the URL | `backend/src/worthpilot/shop.py:42` | Keep public product links that pass safe checks as the source returned them; reject dangerous addresses wholesale and never splice a "similar product link" yourself. Official guidance is to keep query params of variant URLs. [S2] |
| get_product does not pass `selected`, nor check whether the effective selection was loosened | `backend/src/worthpilot/shop.py:289` | Choose SKU with the product's actual returned option names/values and check returned selected, variant.options. The platform may loosen the selection; that cannot be used to claim hard constraints are met. [S2] |
| RAM/SSD cannot be treated as supported generic search attribute filters | Current search only sets price and condition filters | Official listed attribute filters are Size, Color, Target gender; RAM/storage must be verified in concrete variant evidence, not by inventing filter fields. [S2] |
| All offers uniformly valid for 15 minutes | `backend/src/worthpilot/pipeline.py:175` | Shop/Catalog current display prices and stock should be fetched within 10 minutes; use source-level, field-level freshness policies, not a uniform 15 minutes. [S4] |

Offline reproduction: synthetic URL `https://merchant.example.com/products/example?variant=123&ref=fixture-proof` drops `ref` with the current function; a missing variant query param is rejected. This test did not access the merchant and is not a new live integration.

The last actual failure receipt only records two items failing SKU/merchant link verification and one tool error, without the raw failing body. So the "current rejection reason" is known, but whether it was a missing URL, seller domain mismatch, or another field is not; structural diagnostics that are minimal, redacted, and retention-policy-bound must be added before re-verifying.

### Implementation path to evidence completeness

Suggested stages: "product discovery → exact variant → spec evidence → offer and condition → rule verification":

1. Add the official `lookup_catalog` route supporting IDs already given by the source, product URL, or barcode; when returning `inputs.match=featured` it must not be treated as an exact match for a specified variant. [S2]
2. Build matching relationships via platform SKU/variant, brand, and manufacturer part number/MTM/GTIN identifiers; the same series name does not mean the same config.
3. Each fact keeps concrete entity ID, source field/short excerpt, collection time, and applicable scope; distinguish seller claims, platform inference, and manufacturer material; conflicting values stay unknown.
4. If using manufacturer specs, merge only entries matching the concrete sold config into hard constraints; never write a series' top config as the current SKU's config. The official Lenovo V15 G4 AMN material lists multiple memory capacities at once, showing a series page cannot automatically prove a quote's RAM. [M1]
5. Test each source's search, detail, one exact variant, and source errors independently before wiring to the Agent; do not compensate for missing facts by piling on model calls.

### When Shop credentials are actually needed

When continuing with the current Shop MCP read-only catalog, no merchant app needs creating for search. If switching to the direct Catalog API or needing higher quota in the future, the official Agent Identity route exists: Dev Dashboard's Agents → New identity, with the backend holding client ID/secret to obtain a token; the direct Catalog also needs its own UCP profile. That is a different contract from the current Shop MCP and buyer Shop login token — not just adding a key to current config. [S4]

## eBay: app identity and production permission handled separately

The official path given: register Developers Program → get Application Keys for the matching environment → apply for applicable Buy API production access → backend exchanges an Application access token via client_credentials. Search/read products should not mistakenly go through the seller-backend authorization flow. [E1][E2]

- The production access requirements page lists EPN application, business model/prototype and data flow, developer support review, and related agreement processes; it does not guarantee approval or that the current personal account qualifies. [E1]
- Confirm the only need is Browse search and details; do not apply for Order/payment capabilities we have not implemented; do not mechanically apply checkout add-on requirements to read-only features.
- Tokens and approval status differ; local `*_APPROVED=true` is only operator confirmation and grants no official permission.
- `getItem` provides `localizedAspects`, `brand`, `mpn`, `gtin` and other spec/identity entries, but not every seller fills them completely. Current parsing takes only a few English attributes; add field mapping, provenance, and conflict handling. [E3]
- Verify exact variant, currency, condition, and shipping separately; missing tax or shipping means no landed-total claim.

The account owner needs to configure credentials locally; we should implement token lifecycle, production/sandbox separation, and granular errors. Do not send secrets, login state, or full tokens to chat.

## JD: apply for union capability and add the spec API

### Correct entry and conditions that cannot be guaranteed

Enter from `https://union.jd.com/openplatform`. The official JD doc JSON checked is explicitly for "京东联盟API" (JD Union API), not a substitute generic JOS merchant-management interface. [J1][J2]

The official public frontend confirms onboarding, media app, app management, API permission, and advanced-permission application entries; clicking after login was not verified. [J3]

1. Complete onboarding, agreements, and identity verification based on the real entity: `/openplatform/console/entryProcess`.
2. Choose website, APP, or shopping-guide media app per the real business; app management: `/openplatform/console/appmng`, view your own AppKey/App Secret.
3. API console: `/openplatform/console/apiList`; advanced permission application: `/openplatform/groupApply`.
4. Confirm `jd.union.open.goods.query`, `jd.union.open.goods.bigfield.query`, and needed scene permissions separately; ask via official ticket when unclear: `/openplatform/workOrderList`.

Official params explicitly say sceneId=2 needs permission applied for; no separate "apply for sceneId=2 in one click" button was verified, nor full individual/enterprise entry thresholds, traffic, or order thresholds. AppKey, base permission, advanced permission, and scene permission are not the same thing. [J1][J2][J3]

### Verified spec route

- Search: `goods.query` root is `goodsReqDTO`; current input `skuIds` is valid, supported in scene 2, up to 20. Output `skuId` marked deprecated does not mean input `skuIds` is deprecated; do not guess it should be renamed `skuIdList`. [J1]
- Specs: `goods.bigfield.query` root is `goodsReq`; scene 2 `skuIds` up to 10, may specify `fields` to get `baseBigFieldInfo`. Its `propGroups` is a spec param string; `propCode` is deprecated. [J2]
- Both APIs need method/scene permission checks. Docs `auth=false` does not mean anonymous access or no app signature needed.
- `propGroups` is the official spec top-up entry, but docs do not guarantee every laptop SKU has RAM/SSD; real samples are needed to verify structure, units, variant ownership, and completeness. [J2]
- At `backend/src/worthpilot/jd.py:313`, details currently just calls `goods.query` again, without bigfield; getting credentials does not make that development skippable.
- Current requests lack `format=json`, `sign_method=md5`, which the official union system-param component lists; add them and include in signing tests. No real gateway request was made for this, so it cannot claim a confirmed gateway rejection reason. [J3]

Suggested business note to the platform: WorthPilot is a laptop comparison and evidence display tool, not placing orders; please confirm applicable app type, entity qualification, how to apply for both methods and scene 2, spec field scope, quotas, and minimum evidence storage/display/caching requirements. Do not overstate user volume, traffic, or orders.

## Xiaohongshu: official platform and third-party MCP are different routes

Official open-platform public material centers on shop operations, tool/self-use apps, and related content management. No interface or permission explicitly covering cross-site arbitrary note search/detail/comment reads was found in this public check; this is not asserting targeted cooperation or other in-account capabilities do not exist. [X1]

The original author's `xpzouying/xiaohongshu-mcp` at the pinned version uses a browser, QR login, and cookies, navigating search pages and reading page state; it does not use the merchant open-platform API above to fetch notes. Code license, MCP protocol, and platform data permission solve different problems. [X2]

Actionable route:

- First confirm whether the goal is a personal local experiment or an externally served product, and ask the platform about required content access, excerpt storage, and display scope.
- If choosing a third-party MCP, clearly mark it unofficial; the account owner logs in in their own controlled environment. We cannot call QR-login success official open-API permission.
- We handle version pinning, exposing only read-only tools, loopback/private isolation, service auth, log redaction, and error handling. The upstream service contains write operations and browser auto-access; WorthPilot should not expose those.
- `XHS_MCP_TOKEN` is the auth token of a self-built MCP service, not an official Xiaohongshu AppKey or user login cookie; must not reuse the model gateway key.
- The local tool budget can only count WorthPilot→MCP calls; upstream browser requests must be bounded separately and cannot be called the same count.
- Notes are for subjective experience and issue hints; not a substitute for exact SKU price, RAM, storage, condition evidence. When not approved or login invalid, continue showing missing and never fabricate notes.

## Suggested implementation order and acceptance gates

This is a suggestion, not completed implementation or new live integration results:

1. **Do first without new credentials**: Shop structured response, URL, variant, source-level validity, and redacted failure diagnostics; add offline contract tests.
2. **Apply for domestic sources in parallel**: JD Union's two APIs and scene permission. Scope, entry, quota, and storage method depend on the account console or official replies.
3. **Evidence enhancement**: every spec must match an exact SKU; manufacturer series docs are only clues and stay unknown when unmatched.
4. **Layered live acceptance**: test each API read-only first, confirm SKU, spec, URL, currency, then wire to the real Planner/Reviewer/audit within an independently approved call cap; the old ledger is not reset, and no forced recommendation for demo purposes.
5. **Experience extension later**: accept the approved Xiaohongshu source only after the product-evidence chain is stable; never use notes to cover price/spec gaps.

Deliverables should include: explicit entity/purpose/permission scope, redacted request and error records, exact SKU/variant evidence, amount basis and time, independent source acceptance, cancel/rate-limit/authorization-expiry behavior, and visible "not passed, unsupported, unknown" results. HTTP 200, search having results, and the model having an answer are not full pass criteria.

## First-hand references and checkable entries

The following first-hand references were used. The JD Union main doc page is a JS shell, and one public doc request returned 403 and was not retried; field checks used publicly readable JD official doc JSON belonging to the union category, with no product business gateway request. Official static JS was only used to confirm public routes/UI, not as logged-in account permission.

- [S1] Shopify on Shop MCP: `https://shopify.dev/docs/agents/shop-mcp`.
- [S2] Shop product discovery/variant/link rules: `https://shop.dev/docs/search`.
- [S3] Shop response format: `https://shop.dev/docs/quickstart`; tool params: `https://shop.dev/docs/tools`.
- [S4] Catalog API, credentials, and freshness: `https://shop.dev/docs/catalog-api`; usage rules: `https://shopify.dev/docs/agents/catalog#usage-guidelines`.
- [E1] eBay Buy production requirements: `https://developer.ebay.com/api-docs/buy/buy-requirements.html`.
- [E2] OAuth credentials: `https://developer.ebay.com/api-docs/static/oauth-credentials.html`; token types: `https://developer.ebay.com/api-docs/static/oauth-token-types.html`; current Browse docs: `https://developer.ebay.com/develop/api/buy/browse_api.md` explicitly require an Application access token from the client credentials flow. The old standalone client-credentials page redirected then returned 403 this time and is not recorded as read successfully.
- [E3] getItem: `https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/getItem.html`; downloaded official OAS: `https://developer.ebay.com/api-docs/master/buy/browse/openapi/3/buy_browse_v1_oas3.json`, where info.version is v1.20.4.
- [J1] `https://joshome.jd.com/api/detail?id=15153&apiName=jd.union.open.goods.query`.
- [J2] `https://joshome.jd.com/api/detail?id=15429&apiName=jd.union.open.goods.bigfield.query`.
- [J3] Union entry: `https://union.jd.com/openplatform`; official permission UI component: `https://storage.360buyimg.com/pubfree-bucket/unionpc/prod/ffcdc67/openplatform-d91a9049.2d85c0cd.js`; official system-param/onboarding component: `https://storage.360buyimg.com/pubfree-bucket/unionpc/prod/ffcdc67/openplatform-9a53bcac.0833c773.js`.
- [X1] Official entry: `https://open.xiaohongshu.com/`; app-type public index: `https://open.xiaohongshu.com/document/developer/file/109`; official homepage component read directly: `https://fe-static.xhscdn.com/formula-static/open-api/public/resource/js/async/7127.5ce4f96c.js`. Did not fully read the dynamic doc body; the index is not treated as a full-site API catalog.
- [X2] Original author's repo: `https://github.com/xpzouying/xiaohongshu-mcp`; checked `browser/browser.go`, `xiaohongshu/login.go`, `xiaohongshu/search.go`, `xiaohongshu/feed_detail.go`, `mcp_server.go`, and `middleware.go` at pinned version `7f0fe84a319b66d4226d9a71373406b663ffe67c`; not claiming that version is what every deployment uses.
- [M1] Official Lenovo series spec example: `https://psref.lenovo.com/syspool/Sys/PDF/Lenovo/Lenovo_V15_G4_AMN/Lenovo_V15_G4_AMN_Spec.pdf`. Only shows the series has different configs; not bound directly to the last Shop candidates.

Shop docs, eBay requirements/OAS, and JD official JSON copies downloaded this time are in `.data/research-2026-12-23/`. They are public research copies, not product live-integration receipts, and contain no newly generated platform or model credentials.
