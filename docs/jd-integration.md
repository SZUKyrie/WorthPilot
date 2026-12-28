# JD official read-only experimental path

Checked 2026-12-23. **Status: blocked; no live JD product API integration has been done.**

This module is not a JD web scraper and not an unauthorized JD MCP. It implements the official JOS signing protocol and an offline-testable adapter for a single read-only method; without account permissions it sends no requests, does not switch to demo, and does not fabricate prices or specs.

## Official basis and investigation this round

First-hand basis all comes from JD's own sites; no third-party blogs or unconfirmed open-source scrapers were relied on:

| Official entry | What was actually read this round |
| --- | --- |
| `https://jos.jd.com/apilist?apiGroupId=461&apiId=15153&apiName=jd.union.open.goods.query` | Keyword product query API definition, version 1.0, `goodsReqDTO`, `sceneId`, `skuIds`, `queryResult`, price and merchant fields |
| `https://joshome.jd.com/api/detail?id=15153&apiName=jd.union.open.goods.query` | Public doc JSON used by the page above; read successfully, not a product business call |
| `https://joshome.jd.com/api/sdkExampleTemplate?id=15153` | Officially generated SDK request example; checked `UnionOpenGoodsQueryRequest` / `goodsReqDTO`; SDK not installed |
| `https://jos.jd.com/commondoc?listId=33` | API call method details: HTTPS endpoint, system params, UTF-8, signing algorithm |
| `https://joshome.jd.com/doc/getChannelInfoListByTreeId?id=33` | Public doc JSON used by the page above; read successfully |
| `https://jos.jd.com/commondoc?listId=171` | Official gateway error codes; also read corresponding `getChannelInfoListByTreeId?id=171` |
| `https://union.jd.com/openplatform/api/v2?apiName=jd.union.open.goods.query` | Official union catalog page and public frontend source; the page doc request was rate-limited with 403, then stopped — limits were not evaded |

The official public catalog `https://joshome.jd.com/api/index` / `api/list?id=461` was used to confirm real group/API IDs; no business interfaces were guessed. That JOS docs can be read anonymously does not mean business APIs can be called anonymously.

This round found no JD official product MCP that is callable anonymously and provides exact SKU specs. A third-party project name containing "JD MCP" does not mean JD authorization; this module does not install or run such projects. It does not read login pages, bypass captchas/risk control, or import other projects' credentials.

## Important current protocol limits

- `jd.union.open.goods.query` docs explicitly say "requires applying for permission"; having an app key does not automatically grant it.
- `sceneId=2` requires separate scene permission; only that scene allows passing main-site `skuIds` and, with permission, returns main-site product links via `materialUrl`.
- **Official output `skuId` is marked deprecated**. Cannot rely on that field alone from old SDK examples. This module verifies the SKU from the exact `item.jd.com/<numeric SKU>.html` returned by `sceneId=2`; if the old `skuId` appears too it must match.
- `sceneId=1` returns union `itemId` / `jingfen.jd.com/detail/...`, not a main-site SKU. This implementation refuses to pass that off as a concrete main-site variant and does not auto-switch scenes.
- `priceInfo.price` is the list price; `lowestPrice`, post-coupon price, PLUS price, etc. are not substituted. Decimals are used; yuan is not converted from fen, and prices are not rounded to fabricate them.
- This adapter is fixed to `JD_CN` / `CNY`. The currency is a China-market contract; it does not pretend the API returned a `currency` field, does not auto-FX, and does not compare across currencies.
- `skuName` is only a search-result display hint and is not used to extract RAM/disk/CPU/model/condition. Even if the title says "32GB 2TB new", the structured fields stay unknown.
- No reliable laptop RAM/storage-specific field was found in the checked API. Generic `spec`/`specName`/marketing copy are not exact config evidence. `ram_gb`, `storage_gb`, `cpu`, `model` stay `None`, `condition=unknown`.
- `stockState` is officially for ToB sourcing reference only and not applicable to ToC, so `offer.available=None`. `isFreeShipping` has conditional semantics and is not used to set shipping to zero; tax and other fees are likewise unknown.

So even after authorization a query may succeed with no candidate passing RAM, storage, or condition hard constraints. The report must output "insufficient evidence/unknown" and cannot quietly fill specs or guarantee purchasability.

## Main task call contract

Module: `worthpilot.jd`.

```python
from worthpilot.jd import JD_ENDPOINT, JdAdapter, JdConfig

config = JdConfig(
    endpoint=JD_ENDPOINT,
    app_key=settings.jd_app_key,
    app_secret=settings.jd_app_secret,
    allow_calls=settings.allow_jd_calls,
    access_approved=settings.jd_access_approved,
    storage_approved=settings.jd_storage_approved,
    scene2_approved=False,
)
adapter = JdAdapter(config, client)
```

`scene2_approved` **must be mapped from an independent, explicit authorization confirmation** — never hard-coded `True` in the factory, and generic access permission must not be automatically equated with that scene permission. The main Settings should add `jd_scene2_approved` and `jd_endpoint`; missing endpoint/scene permission keeps it blocked.

The main task may also specify `app_key_env` / `app_secret_env` referring to process environment variables instead of explicit SecretStr; default names are `JD_APP_KEY` / `JD_APP_SECRET`. Explicit values (including empty) take priority; an empty value will not "look elsewhere for a usable key". This module does not scan config directories, does not start Codex, and does not read model gateway credentials.

Methods:

- `search(request: ShoppingRequest, query: str | None = None) -> list[str]`: `JD_CN/CNY/laptop` only; default keyword "笔记本电脑" (laptop); one page, at most 6 concrete SKUs.
- `details(item_id: str) -> ProductCandidate`: only IDs returned by this adapter's search are allowed; calls the same official `goods.query` method again with `sceneId=2, skuIds=[exact ID]` to verify; does not fabricate an unknown detail method.
- `search_view: list[dict]`: matches the current Agent concatenation contract; each item has `id/title/url`, rejection count, and a title-is-not-spec-evidence note; allows the Agent to choose from searched IDs. `search_notices` separately keeps non-exact-SKU rejection counts.
- `capabilities()`: read-only method allowlist, market, currency, request/candidate limits, spec capability, and unverified status.
- `health()`: local config/permission gate check, **makes no network request**; returns `blocked` or `configured_not_verified`, not a fake healthy probe success.

The caller provides a clean `httpx.AsyncClient` (no auto-retry transport, no unrelated Cookie/Authorization), and the adapter neither owns nor closes it. Each run uses its own adapter; `allowed_ids` is this round's candidate allowlist, cleared on a new search, and not shared across users/tasks.

With legitimate user delegation, `access_token: SecretStr` or explicit `access_token_env` can be configured; docs mark this method `auth=false` and no token is required by default. If an explicitly referenced token env var is missing, block; do not silently ignore.

### Domain and evidence wiring

The main task extends existing domain enums: `JD_CN`, `CNY`, `Offer.source=jd_union`, `Evidence.source_kind=jd_authorized`, and selects the adapter by this request's market; this module does not change config, pipeline, API, or UI.

Returned `ProductCandidate.field_sources` / `source_excerpts` include concrete field paths and minimum values; no full raw responses, coupons, marketing copy, order info, or signatures are persisted. The caller generates Evidence `evidence_id`, owner/run/tool execution, `collected_at/expires_at`, and associates it with the concrete candidate.

The gate `storage_approved` must cover the local storage policy; it is not an operation to obtain permission. This round did not confirm the account's data-reuse/cache retention period, so long-term storage cannot be advertised as allowed by default. Wiring should use the existing local evidence expiry/deletion mechanism and not enable cross-run JD caching; evidence TTL may start from the local conservative 15-minute value, but always the shorter of that and the account terms' allowed period — if terms are unclear, do not tick storage permission.

### Request protocol

- Single endpoint: explicit `https://api.jd.com/routerjson`. Rejects arbitrary proxies, HTTP, other JOS-style endpoints, and redirects; does not append `/api`.
- System fields: `method`, `app_key`, GMT+8 `timestamp`, this method's version `v=1.0`, `360buy_param_json`, optional `access_token`, `sign`.
- Signing: all params except sign joined as key/value in ascending key order, secret wrapped at both ends, UTF-8 MD5 then uppercase. The algorithm uses MD5 per JD protocol requirements and is not a general security-hash recommendation.
- POST form, credentials never in the URL. Caller and deployment logs must not record request body / headers.
- Default request timeout 15 s, at most 12 HTTP attempts, at most 1 MB response, JSON depth limit 20; failures count and are **not auto-retried**. The main task must still atomically reserve the shared tool budget and handle cancel/total deadline.
- Accepts the official `jd_union_open_goods_query_responce.queryResult` object or JSON string; parses Decimal; only business `201` counts as no match. Other errors are not treated as an empty catalog and do not degrade to demo.
- Product links keep only exact `item.jd.com/<SKU>.html`, normalized to HTTPS; no tracking affiliate links, short links, union-ID links, checkout/cart links, and no product page scraping.

## External blockers and live acceptance

This round only checked whether relevant env vars exist without printing values: `JD_APP_KEY`, `JD_APP_SECRET`, `JD_ACCESS_TOKEN`, etc. are not provided. No signed business request, login, permission application, purchase, or order was done; no paid model was called.

Before a real start the following are needed:

1. User-owned JD union/JOS app and app secret; do not copy third-party project credentials.
2. Official confirmation of `jd.union.open.goods.query` permission and `sceneId=2` permission.
3. Explicit minimal fact/evidence storage permission and retention period.
4. Explicitly enable endpoint, allow_calls, and the three authorization/storage confirmations.
5. With user permission, run a bounded read-only search and single-SKU detail acceptance, recording actual request count, returned SKUs, price collection time, missing evidence, and official error codes; never log credentials.

Offline verification commands (MockTransport, no network, no cost):

```bash
cd backend
.venv/bin/pytest tests/test_jd.py -q
.venv/bin/ruff check src/worthpilot/jd.py tests/test_jd.py
```

Offline passing only proves protocol construction and failure guards match these tests; **it does not prove the account is authorized, real products were fetched, or the JD path works**.

Actually verified this round: 64 offline MockTransport tests pass, and Ruff check and format check pass on the changed Python files; no JD business network calls, no model calls.

## 2026-12-26: F5 JD browser fallback (basic version implemented, not live-verified)

Status: **basic version implemented**, only offline tests pass; no real browser visited JD on this machine, and there is no record of logged-in or risk-control page testing. It is not the official JD API and not the official MCP.

Trigger: `WP_DATA_MODE=live`, request market `JD_CN` (CNY), and the official JD entry is still blocked (credentials or authorization not configured). Demo mode does not trigger it and follows the existing demo flow.

Flow:

1. Chat first sends a `jd_browser_access` authorization request (explaining Why / What happens / Sign-in; states it uses a dedicated browser profile, read-only search-page display price, not post-coupon/final price, low frequency, does not bypass captcha or risk control, and no other automatic entry is used after refusal). Before user consent no browser is opened and no request is sent.
2. Only after the user replies yes: `worthpilot.jd_browser.JdBrowserAdapter` opens `https://search.jd.com/Search?keyword=...` in headless mode with a dedicated browser profile (`WP_DATA_DIR/jd-browser-profile`, not the user's daily browser), parses only the title and `.p-price` display price of `li.gl-item[data-sku]`, at most 6 items; `Offer.source="jd_browser"`, `price_scope=search_page_display_price`.
3. The reply shows only the search-page display price and notes it is not post-coupon/final price and specs are unverified.
4. On a login page: open a dedicated browser window for the user to log in themselves (no login on their behalf, no passwords, no QR scanning); authorization stays granted but unexecuted; retry after the user replies yes; reply no revokes authorization and stops, using no other automatic entry.
5. On a captcha/risk-control page: stop immediately, no retry, enter a backoff window (starts at 30 s, doubles exponentially, capped at 300 s), and reply explaining captcha/risk control is never bypassed.
6. Low frequency and serial: an in-process thread lock serializes; two requests are at least `WP_JD_BROWSER_MIN_INTERVAL_SECONDS` apart (default 8 s, minimum 8) plus jitter (default 0–4 s); same-keyword results cached for `WP_JD_BROWSER_CACHE_TTL_SECONDS` (default 300 s, minimum 300).
7. Address allowlist allows only HTTPS `www.jd.com` and `search.jd.com`, rejecting userinfo, ports, other domains; keyword limited to 200 chars, rejecting control characters and `://`.
8. Without explicit enablement (`WP_ALLOW_JD_BROWSER_CALLS=true`) or with no dedicated profile directory, block directly without trying other entries.

Config (all off by default; blocked when not enabled): `WP_ALLOW_JD_BROWSER_CALLS`, `WP_JD_BROWSER_CHROME_PATH` (optional; auto-finds Chrome/Chromium/Edge), `WP_JD_BROWSER_MIN_INTERVAL_SECONDS`, `WP_JD_BROWSER_JITTER_SECONDS`, `WP_JD_BROWSER_CACHE_TTL_SECONDS`, `WP_JD_BROWSER_TIMEOUT_SECONDS` (default 30 s). The profile directory is fixed to `WP_DATA_DIR/jd-browser-profile`.

Module: `worthpilot.jd_browser` (config, HTML parsing, Chrome driver, adapter) and `worthpilot.jd_fallback` (authorization flow, reply text, execution entry). Both chat and API consent-reply are wired to execution.

Offline verification: `backend/tests/test_jd_browser.py` (35 tests, fake driver + fake clock, no browser, no network). Does not prove real search-page structure, login state, or risk-control behavior; when real page structure changes parsing may be empty (`parse_error`, no price shown).
