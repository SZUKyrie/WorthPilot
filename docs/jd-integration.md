# 京东官方只读实验链路

核对日期：2026-12-23。**状态：blocked，未做真实京东商品接口联调。**

此模块不是京东网页爬虫，也不是无授权京东 MCP。它实现京东官方 JOS 签名协议和单一只读方法的离线可测 adapter；没有账号权限时不发请求，不切换 demo，不伪造价格或规格。

## 官方依据与本轮调查

一手依据均来自京东自身站点；未依赖第三方博客或未经确认的开源爬虫：

| 官方入口 | 本轮实际读取内容 |
| --- | --- |
| `https://jos.jd.com/apilist?apiGroupId=461&apiId=15153&apiName=jd.union.open.goods.query` | 关键词商品查询接口定义，版本 1.0，`goodsReqDTO`，`sceneId`，`skuIds`，`queryResult`，价格和商家字段 |
| `https://joshome.jd.com/api/detail?id=15153&apiName=jd.union.open.goods.query` | 上述页面使用的公开文档 JSON；成功读取，不是商品业务调用 |
| `https://joshome.jd.com/api/sdkExampleTemplate?id=15153` | 官方生成的 SDK 请求示例；核对 `UnionOpenGoodsQueryRequest` / `goodsReqDTO`，未安装 SDK |
| `https://jos.jd.com/commondoc?listId=33` | API 调用方法详解：HTTPS 端点、系统参数、UTF-8、签名算法 |
| `https://joshome.jd.com/doc/getChannelInfoListByTreeId?id=33` | 上述页面使用的公开文档 JSON；成功读取 |
| `https://jos.jd.com/commondoc?listId=171` | 官方网关错误码；同时读取对应 `getChannelInfoListByTreeId?id=171` |
| `https://union.jd.com/openplatform/api/v2?apiName=jd.union.open.goods.query` | 官方联盟目录页面及公开前端源码；页面文档请求受到 403 限制后停止，不规避限制 |

官方公开目录 `https://joshome.jd.com/api/index` / `api/list?id=461` 用于确认真实 group/API ID，未猜测业务接口。JOS 文档可匿名读取不代表业务接口可匿名调用。

本轮未核实到可匿名调用、可提供精确 SKU 规格的京东官方商品 MCP。第三方项目名称含“京东 MCP”不代表京东授权，本模块不安装或运行这些项目。不读取登录页面、不绕过验证码/风控、不导入其他项目凭证。

## 重要的当前协议限制

- `jd.union.open.goods.query` 文档明确写明“需要申请权限”；不是拿到 app key 就自动获准。
- `sceneId=2` 需要独立场景权限；只有该场景允许传入主站 `skuIds`，并在有权限时通过 `materialUrl` 返回主站商品链接。
- **官方输出 `skuId` 已标注下线**。不能只依据旧 SDK 示例中的该字段。本模块从 `sceneId=2` 返回的精确 `item.jd.com/<数字SKU>.html` 验证 SKU；如旧 `skuId` 同时出现，必须一致。
- `sceneId=1` 返回联盟 `itemId` / `jingfen.jd.com/detail/...`，不是主站 SKU。本实现拒绝以其冒充具体主站变体，不自动切换场景。
- `priceInfo.price` 是商品标价；`lowestPrice`、券后价、PLUS 价等不作为替代。使用 Decimal，不将元按分换算，不四舍五入补造价格。
- 本适配器固定 `JD_CN` / `CNY`。币种是中国市场合同，不假称接口返回了 `currency` 字段，不自动汇率转换或跨币种比较。
- `skuName` 仅作为搜索结果展示提示，不用于提取 RAM/硬盘/CPU/型号/成色。即使标题写“32GB 2TB 全新”，相应结构化字段仍未知。
- 已核对接口没有可靠的笔记本 RAM/硬盘专用字段。通用 `spec`/`specName`/营销文案不作精确配置证据。`ram_gb`、`storage_gb`、`cpu`、`model` 保持 `None`，`condition=unknown`。
- `stockState` 官方说明仅供 ToB 选品参考、ToC 不适用，所以 `offer.available=None`。`isFreeShipping` 存在条件语义，不据此补运费为零；税费和其他费用同样未知。

因此，即使授权后查询成功，也可能没有能通过内存、硬盘、成色硬约束的候选。报告必须输出“证据不足/未知”，不能因此偷偷补规格或保证可购买。

## 主任务调用合同

模块：`worthpilot.jd`。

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

`scene2_approved` **必须由独立、明确的授权确认映射**，不得在工厂里写死 `True`，也不能把通用访问许可自动等同于该场景许可。主 Settings 建议增加 `jd_scene2_approved` 和 `jd_endpoint`；未填写端点/场景许可时保留阻塞。

主任务也可不用显式 SecretStr，而指定 `app_key_env` / `app_secret_env` 引用进程环境变量；默认名称为 `JD_APP_KEY` / `JD_APP_SECRET`。显式值（包括空值）优先，不会因为空值从别处“找一个可用密钥”。本模块不扫描配置目录、不启动 Codex、不读取模型网关凭证。

方法：

- `search(request: ShoppingRequest, query: str | None = None) -> list[str]`：仅 `JD_CN/CNY/laptop`；默认关键词“笔记本电脑”；一页、最多 6 个具体 SKU。
- `details(item_id: str) -> ProductCandidate`：仅允许当前 adapter 搜索返回的 ID；再次调用同一个官方 `goods.query` 方法，以 `sceneId=2, skuIds=[精确ID]` 核对，不伪造未知的详情方法。
- `search_view: list[dict]`：与当前 Agent 拼接契约一致；每项含 `id/title/url`、拒绝数量、标题非规格证据提示；可供 Agent 选择已搜索 ID。`search_notices` 单独保留非精确 SKU 拒绝计数。
- `capabilities()`：只读方法白名单、市场、币种、请求/候选上限、规格能力和未验证状态。
- `health()`：本地配置/权限门槛检查，**不发网络请求**；返回 `blocked` 或 `configured_not_verified`，不返回假健康探针成功。

调用方提供干净的 `httpx.AsyncClient`（不要设置带自动重试的 transport 或放入无关 Cookie/Authorization），adapter 不拥有或关闭该 client。每个运行使用独立 adapter；`allowed_ids` 是本轮候选白名单，新搜索清空，不跨用户/任务共享。

如有合法用户委托授权，可配置 `access_token: SecretStr` 或显式 `access_token_env`；文档对此方法标记 `auth=false`，未默认要求 token。显式引用 token 环境变量却缺失时阻塞，不静默忽略。

### 域与证据接线

主任务负责扩展既有域枚举：`JD_CN`、`CNY`、`Offer.source=jd_union`、`Evidence.source_kind=jd_authorized`，以及按本次请求市场选择 adapter；本模块不改配置、pipeline、API 或 UI。

返回的 `ProductCandidate.field_sources` / `source_excerpts` 包含具体字段路径及最小值；不持久化完整原始响应、优惠券、营销文案、订单信息或签名。由调用方生成 Evidence 的 `evidence_id`、owner/run/tool execution、`collected_at/expires_at`，并关联到具体候选。

权限门槛 `storage_approved` 必须覆盖当地保存策略；它不是取得许可的操作。本轮未确认账号的数据再利用/缓存期限，不能宣传默认允许长期存储。接线方应使用既有本地证据到期/删除机制，不启用跨运行京东缓存；证据 TTL 可从本地 15 分钟保守值起，但始终取账号条款允许期限的更短者，条款不清楚就不勾选保存许可。

### 请求协议

- 唯一端点：显式 `https://api.jd.com/routerjson`。拒绝任意代理、HTTP、其他 JOS 风格端点及重定向，不拼接 `/api`。
- 系统字段：`method`、`app_key`、GMT+8 `timestamp`、本方法版本 `v=1.0`、`360buy_param_json`、可选 `access_token`、`sign`。
- 签名：除 sign 外的参数按 key 升序连接 key/value，secret 包裹两端，UTF-8 MD5 后大写。算法按京东协议要求使用 MD5，不作为通用安全哈希建议。
- POST 表单，不把凭证放进 URL。调用方和部署日志禁止记录请求 body / headers。
- 默认请求超时 15 秒、最多 12 次 HTTP 尝试、最多 1 MB 响应、JSON 深度上限 20；失败计入，**不自动重试**。主任务仍须原子预留共享工具预算、处理取消/总时限。
- 接受官方 `jd_union_open_goods_query_responce.queryResult` 的对象或 JSON 字符串；解析 Decimal；业务 `201` 才当无匹配。其他错误不当空目录，不降级为 demo。
- 商品链接仅保留精确 `item.jd.com/<SKU>.html`，规范化为 HTTPS；不跟踪返佣链接、短链、联盟 ID 链接、checkout/cart 链接，也不发起商品页面抓取。

## 外部阻塞和真实验收

本轮仅检查相关环境变量是否存在，未输出值：`JD_APP_KEY`、`JD_APP_SECRET`、`JD_ACCESS_TOKEN` 等未提供。没有进行签名业务请求、登录、申请权限、购买或下单；没有调用任何付费模型。

真实启动之前需要：

1. 用户自有京东联盟/JOS 应用及应用密钥，不复制第三方项目凭证。
2. 官方确认 `jd.union.open.goods.query` 权限及 `sceneId=2` 权限。
3. 明确最小事实/证据保存权限与保留期限。
4. 显式启用 endpoint、allow_calls 和三项授权/保存确认。
5. 用户许可下进行有界只读搜索和单 SKU 详情验收，记录实际请求次数、返回 SKU、价格采集时间、证据缺失及官方错误码；不日志化凭证。

离线验证命令（MockTransport，不联网、不收费）：

```bash
cd backend
.venv/bin/pytest tests/test_jd.py -q
.venv/bin/ruff check src/worthpilot/jd.py tests/test_jd.py
```

离线通过只证明协议构造和失败防护符合这些测试，**不证明账号已授权、真实商品已取到或京东链路已跑通**。

本轮实际验证：64 项离线 MockTransport 测试通过，所改 Python 文件的 Ruff 检查及格式检查通过；无京东业务网络调用、无模型调用。

## 2026-12-26：F5 京东浏览器兜底（已实现基础版本，未真实联网验证）

状态：**已实现基础版本**，仅离线测试通过；本机没有运行真实浏览器访问京东，也没有登录态或风控页面实测记录。它不是京东官方 API，也不是官方 MCP。

触发条件：`WP_DATA_MODE=live`、请求市场为 `JD_CN`（CNY）、且官方京东入口仍被阻塞（凭证或授权未配置）。Demo 模式不触发，仍走原有 demo 流程。

流程：

1. 聊天中先发出 `jd_browser_access` 授权请求（解释 Why / What happens / Sign-in，说明使用专用浏览器配置、只读搜索页展示价、不是券后价/最终价、低频、不绕过验证码与风控、拒绝后不使用任何其他自动入口）。用户同意前不打开浏览器、不发任何请求。
2. 用户回复允许后才执行：`worthpilot.jd_browser.JdBrowserAdapter` 用专用浏览器 profile（`WP_DATA_DIR/jd-browser-profile`，不是用户日常浏览器）以无头模式打开 `https://search.jd.com/Search?keyword=...`，只解析 `li.gl-item[data-sku]` 的标题与 `.p-price` 展示价，最多 6 条；`Offer.source="jd_browser"`，`price_scope=search_page_display_price`。
3. 回复只展示搜索页展示价并注明不是券后价/最终价、规格未经核验。
4. 遇到登录页：打开专用浏览器窗口让用户自己登录（不代登录、不碰密码、不扫码）；授权保持 granted 但未执行，用户回复 yes 后重试；回复 no 则撤销授权并停止，不再使用其他自动入口。
5. 遇到验证码/风控页：立即停止、不重试，进入退避窗口（30 秒起，指数翻倍，封顶 300 秒），回复说明永不绕过验证码或风控。
6. 低频与串行：同进程内线程锁串行，两次请求至少间隔 `WP_JD_BROWSER_MIN_INTERVAL_SECONDS`（默认 8 秒，最小 8）+ 抖动（默认 0–4 秒）；同一关键词结果缓存 `WP_JD_BROWSER_CACHE_TTL_SECONDS`（默认 300 秒，最小 300）。
7. 地址白名单只允许 HTTPS 的 `www.jd.com` 与 `search.jd.com`，拒绝 userinfo、端口、其他域名；关键词限制长度 200、拒绝控制字符与 `://`。
8. 未显式启用（`WP_ALLOW_JD_BROWSER_CALLS=true`）或没有专用 profile 目录时直接阻塞，不尝试其他入口。

配置（默认全部关闭，不启用时阻塞）：`WP_ALLOW_JD_BROWSER_CALLS`、`WP_JD_BROWSER_CHROME_PATH`（可选，自动查找 Chrome/Chromium/Edge）、`WP_JD_BROWSER_MIN_INTERVAL_SECONDS`、`WP_JD_BROWSER_JITTER_SECONDS`、`WP_JD_BROWSER_CACHE_TTL_SECONDS`、`WP_JD_BROWSER_TIMEOUT_SECONDS`（默认 30 秒）。profile 目录固定为 `WP_DATA_DIR/jd-browser-profile`。

模块：`worthpilot.jd_browser`（配置、HTML 解析、Chrome 驱动、adapter）与 `worthpilot.jd_fallback`（授权流程、回复文案、执行入口）。聊天与 API 的 consent-reply 均接入了执行。

离线验证：`backend/tests/test_jd_browser.py`（35 项，假驱动 + 假时钟，不启动浏览器、不联网）。不证明真实搜索页结构、登录态或风控表现；真实页面结构变化时可能解析为空（`parse_error`，不显示价格）。
