# 商品证据与平台接入调查

核查日期：2026-12-23。范围：官方公开文档、官方公开文档 JSON、官方前端公开入口、第三方 MCP 原作者源码，以及 WorthPilot 本地实现和已有真实回执。未登录平台、注册应用、读取账号凭证、调用商品业务接口或付费模型；唯一代码行为验证是离线合成 URL 经过现有纯解析函数的结果。

## 结论与证据等级

- Shop 匿名搜索/详情不需要 API Key；当前障碍不能笼统归因于缺凭证。[S1]
- 本地 Shop 解析、变体选择、链接保留和报价有效期有需整改之处。代码事实与官方契约不一致，不等于已经定位上次每个失败响应的具体原因。
- 京东联盟有大字段规格接口；当前只实现搜索/重查价格，补凭证不会自动补齐规格。[J1][J2]
- eBay 的应用凭证、短期 token 和生产访问审批是不同层次；不把 Sandbox 成功当成真实市场成功。[E1][E2]
- 第三方小红书 MCP 的登录态不是小红书官方全站内容 API 授权。公开官方资料未找到覆盖本项目任意笔记读取的明确接口/许可，不能据此断言该类合作不存在。[X1][X2]

“已核实”指资料或代码明确支持；“建议”指待实施设计；“未确认”指需要账号控制台、平台答复或新的授权测试。公开文档不能证明某个账号已经获批。

## Shop：先修实现，不必先申请密钥

官方 Shopify 页面明确将 Shop MCP 指向 `https://mcp.shop.com/`，完整文档在 `shop.dev`；这不是 Shopify 单店 Admin API。搜索、lookup、详情无需账号。[S1][S2]

| 已核实问题 | 当前位置 | 整改方向（尚未实施） |
| --- | --- | --- |
| 只读取文本 content，没有优先消费结构化结果 | `backend/src/worthpilot/shop.py:208` | 按 `structuredContent` 解析，文本仅作兼容；区分工具错误与字段解析失败。[S3] |
| 链接只允许固定路径，强制 variant 参数，重建 URL 时删掉其他参数 | `backend/src/worthpilot/shop.py:42` | 安全校验通过的公开商品链接按来源原样保留；危险地址整体拒绝，不能自行拼接“相似商品链接”。官方要求保留变体 URL 的查询参数。[S2] |
| get_product 未传 selected，也没有核对有效选择是否被放宽 | `backend/src/worthpilot/shop.py:289` | 用商品实际返回的选项名/值选择 SKU，并核对返回 selected、variant.options。平台可能放宽选择，不能因此宣称满足硬条件。[S2] |
| RAM/SSD 不能当成已支持的通用搜索属性过滤器 | 当前搜索只设价格和成色过滤 | 官方列出的属性过滤器是 Size、Color、Target gender；内存/存储必须在具体变体证据中核验，不能编造过滤字段。[S2] |
| 所有报价统一 15 分钟有效 | `backend/src/worthpilot/pipeline.py:175` | Shop/Catalog 当前展示价格、库存应在 10 分钟内获取；采用来源级、字段级新鲜度策略，不能统一套 15 分钟。[S4] |

离线复现：合成地址 `https://merchant.example.com/products/example?variant=123&ref=fixture-proof` 经当前函数会丢弃 `ref`；无 variant 查询参数时被拒绝。这个测试没有访问商家，也不是新一次真实联调。

上次实际失败回执只记录两项无法核验具体 SKU/商家链接、一项工具错误，没有保存对应原始失败正文。因此可以确定“当前拒绝理由”，不能确定究竟是缺 URL、卖家域名不匹配还是其他字段导致；必须补最小、脱敏、受保留策略限制的结构诊断后再验证。

### 证据完整性的实施路径

建议按“商品发现 → 精确变体 → 规格证据 → 报价与条件 → 规则核验”分阶段实施：

1. 增加官方 `lookup_catalog` 路线，支持来源已给出的 ID、商品 URL 或条码；返回 `inputs.match=featured` 时不能当成指定变体精确匹配。[S2]
2. 以平台 SKU/variant、品牌和厂商料号/MTM/GTIN 等标識建立匹配关系；系列名称相同不表示配置相同。
3. 每个事实保留具体实体 ID、来源字段/短摘录、采集时间和适用范围；区分卖家声明、平台推断和厂商资料，冲突时保持未知。
4. 如使用厂商规格，只把能够匹配具体售卖配置的条目并入硬条件；不能把某系列最高配置写成当前 SKU 配置。官方 Lenovo V15 G4 AMN 资料就同时列有不同内存容量，说明系列页不能自动证明某报价的 RAM。[M1]
5. 每个来源先独立测搜索、详情、一个精确变体及来源错误，再接回 Agent；不靠不断增加模型调用次数补缺失事实。

### 什么时候才需要 Shop 的凭证

继续使用当前 Shop MCP 只读目录时，不需要为搜索去创建商家应用。如果将来改用直接 Catalog API、需要更高额度，官方另有 Agent Identity 路线：Dev Dashboard 的 Agents → New identity，后端保管 client ID/secret，换取 token；直接 Catalog 还需要自己的 UCP profile。它与当前 Shop MCP、买家 Shop 登录 token 是不同契约，不是给当前配置随便加一个 key。[S4]

## eBay：应用身份与生产权限分开办

官方文档给出的路线是：注册 Developers Program → 获取对应环境 Application Keys → 申请适用的 Buy API 生产访问 → 由后端按 client_credentials 换取 Application access token。搜索/读取商品不应误走卖家后台授权流程。[E1][E2]

- 生产接入要求页给出 EPN 申请、业务模式/原型和数据流、开发者支持审核及相关协议流程；不保证申请成功，也不保证当前个人账号符合条件。[E1]
- 确认需求仅为 Browse 搜索和详情，不申请我们没有实现的 Order/支付能力；不要把结账附加要求机械套到只读功能。
- token 和批准状态不同；本机 `*_APPROVED=true` 只是操作者确认，不会开通官方权限。
- `getItem` 提供 `localizedAspects`、`brand`、`mpn`、`gtin` 等规格/身份入口，但不保证每个卖家完整填报。当前解析只取少量英文属性，应补字段映射、来源和冲突处理。[E3]
- 精确变体、币种、成色和运费各自核验；缺税费或运费不能宣称到手总价。

账号拥有者需在本机配置凭证；我们应实现 token 生命周期、生产/沙箱隔离和细分错误。不要把密钥、登录态或完整 token 发到聊天中。

## 京东：申请联盟能力，并新增规格接口

### 正确入口与不能保证的条件

从 `https://union.jd.com/openplatform` 进入。此次查阅的京东官方文档 JSON 明确属于“京东联盟API”，不是拿泛 JOS 商家管理接口替代。[J1][J2]

官方公开前端确认了入驻、媒体应用、应用管理、接口权限与高级权限申请入口；没有登录账号验证点击后的实际可用性。[J3]

1. 根据真实主体完成入驻、协议和身份认证：`/openplatform/console/entryProcess`。
2. 按真实业务选择网站、APP 或导购媒体应用；应用管理：`/openplatform/console/appmng`，查看自己的 AppKey/App Secret。
3. 接口控制台：`/openplatform/console/apiList`；高级权限申请：`/openplatform/groupApply`。
4. 分别确认 `jd.union.open.goods.query`、`jd.union.open.goods.bigfield.query` 及所需场景权限；不明确时通过官方工单询问：`/openplatform/workOrderList`。

官方参数明确 sceneId=2 要申请权限；没有核实到一个独立的“sceneId=2 一键申请”按钮，也没有核实完整的个人/企业准入门槛、流量或订单阈值。不能把 AppKey、基础权限、高级权限或场景权限视为同一件事。[J1][J2][J3]

### 已核实的规格路线

- 搜索：`goods.query` 的请求根是 `goodsReqDTO`；当前输入 `skuIds` 有效，场景 2 支持，最多 20 个。输出 `skuId` 标为下线并不等于输入 `skuIds` 下线，不能猜改成 `skuIdList`。[J1]
- 规格：`goods.bigfield.query` 的请求根是 `goodsReq`；场景 2 的 `skuIds` 最多 10 个，可指定 `fields` 获取 `baseBigFieldInfo`。其 `propGroups` 是规格参数字符串；`propCode` 已废弃。[J2]
- 两接口都需核对方法/场景权限。文档的 `auth=false` 不等于匿名访问或不需要应用签名。
- `propGroups` 是官方补规格入口，但文档不保证每个笔记本 SKU 都含 RAM/SSD；需要实际样本验证结构、单位、变体归属与完整性。[J2]
- 当前 `backend/src/worthpilot/jd.py:313` 的详情只是再次请求 `goods.query`，没有接入 bigfield；拿到凭证后这项开发仍不能省略。
- 当前请求缺少 `format=json`、`sign_method=md5`，官方联盟系统参数组件列出这些参数；应补齐并纳入签名测试。没有因此请求过真实网关，不能说已证实网关拒绝原因。[J3]

建议给官方的业务说明：WorthPilot 是笔记本商品比较与证据展示工具，不下单；请确认适用应用类型、主体资格、两个方法及场景 2 如何申请、规格字段范围、调用额度，以及最小证据的保存/展示/缓存要求。不要虚报用户体量、流量或订单。

## 小红书：官方平台与第三方 MCP 是两条不同路线

官方开放平台公开资料围绕店铺经营、工具型/自用型应用和相关内容管理。没有在本次公开核查中找到明确覆盖跨全站任意笔记搜索/详情/评论读取的接口及许可；这不是断言定向合作或账号内其他能力不存在。[X1]

原作者 `xpzouying/xiaohongshu-mcp` 的固定版本源码采用浏览器、二维码登录及 cookies，会导航搜索页面并读取网页状态；并不是用上述商家开放平台 API 获取笔记。代码许可证、MCP 协议和平台数据许可分别解决不同问题。[X2]

可操作路线：

- 先确认目标是个人本机实验还是可对外服务的产品，并向官方询问所需内容访问、摘录保存和展示范围。
- 若选择第三方 MCP，明确标记非官方；由账号拥有者在自己的受控环境登录。我们不能把扫码成功称为取得官方开放接口权限。
- 我们负责锁定版本、仅开放只读工具、回环/私网隔离、服务鉴权、日志脱敏与错误处理。上游服务包含写操作和浏览器自动访问，WorthPilot 不应开放这些操作。
- `XHS_MCP_TOKEN` 是自建 MCP 服务的认证 token，不是小红书官方 AppKey 或用户登录 cookie；不得复用模型网关密钥。
- 本地工具预算只能统计 WorthPilot 到 MCP 的调用；上游浏览器请求数须单独约束，不能把它们说成相同计数。
- 笔记用于主观体验、问题线索；不替代精确 SKU 的价格、内存、存储和成色证据。尚未获准或登录无效时继续显示缺失，不伪造笔记。

## 建议实施顺序与验收门槛

这是建议，不是已经完成的实现或新的真实联调结果：

1. **无需新增凭证先做**：Shop 结构化响应、URL、变体、来源级有效期和脱敏失败诊断；补离线合同测试。
2. **并行申请国内源**：京东联盟两个接口和场景权限。范围、准入、额度和保存方式应以账号实际控制台或官方回复为准。
3. **证据增强**：每个规格必须匹配精确 SKU；厂商系列文档仅作为线索，无法对应时继续 unknown。
4. **分层真实验收**：先逐接口只读测试，确认 SKU、规格、URL和币种，再在独立批准的调用上限内接回真实 Planner/Reviewer/审计；旧账本不重置，不为了演示强制推荐。
5. **体验扩展后置**：商品证据链稳定后再验收已获准的小红书来源；不得用笔记掩盖价格/规格缺口。

交付应包含：明确主体/用途/权限范围，脱敏请求与错误记录，精确 SKU/variant 证据、金额口径与时间，独立来源验收，取消/限流/授权失效行为，以及“未通过、不支持、未知”的可见结果。HTTP 200、搜索有结果、模型有回答都不是完整通过标准。

## 一手资料与可复核入口

以下为本次使用的一手资料。京东联盟主文档页面是 JS 壳，其中一条公开文档请求返回 403 后未继续；字段核对改用可公开读取、归属联盟类别的京东官方文档 JSON，没有请求商品业务网关。官方静态 JS 仅用于确认公开路由/界面，不替代已登录账号权限。

- [S1] Shopify 对 Shop MCP 的说明：`https://shopify.dev/docs/agents/shop-mcp`。
- [S2] Shop 商品发现/变体/链接规则：`https://shop.dev/docs/search`。
- [S3] Shop 返回格式：`https://shop.dev/docs/quickstart`；工具参数：`https://shop.dev/docs/tools`。
- [S4] Catalog API、凭证及新鲜度：`https://shop.dev/docs/catalog-api`；使用规则：`https://shopify.dev/docs/agents/catalog#usage-guidelines`。
- [E1] eBay Buy 生产要求：`https://developer.ebay.com/api-docs/buy/buy-requirements.html`。
- [E2] OAuth 凭证：`https://developer.ebay.com/api-docs/static/oauth-credentials.html`；token 类型：`https://developer.ebay.com/api-docs/static/oauth-token-types.html`；当前 Browse 文档：`https://developer.ebay.com/develop/api/buy/browse_api.md` 明确要求 client credentials 流程取得的 Application access token。旧 client-credentials 独立页面本次重定向后返回 403，不把它记为已读取成功。
- [E3] getItem：`https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/getItem.html`；本次下载的官方 OAS：`https://developer.ebay.com/api-docs/master/buy/browse/openapi/3/buy_browse_v1_oas3.json`，其中 info.version 为 v1.20.4。
- [J1] `https://joshome.jd.com/api/detail?id=15153&apiName=jd.union.open.goods.query`。
- [J2] `https://joshome.jd.com/api/detail?id=15429&apiName=jd.union.open.goods.bigfield.query`。
- [J3] 联盟入口：`https://union.jd.com/openplatform`；官方权限界面组件：`https://storage.360buyimg.com/pubfree-bucket/unionpc/prod/ffcdc67/openplatform-d91a9049.2d85c0cd.js`；官方系统参数/入驻组件：`https://storage.360buyimg.com/pubfree-bucket/unionpc/prod/ffcdc67/openplatform-9a53bcac.0833c773.js`。
- [X1] 官方入口：`https://open.xiaohongshu.com/`；应用类型公开索引：`https://open.xiaohongshu.com/document/developer/file/109`；直接读取的官方首页组件：`https://fe-static.xhscdn.com/formula-static/open-api/public/resource/js/async/7127.5ce4f96c.js`。未完整读取动态文档正文，不将索引当作全站接口目录。
- [X2] 原作者仓库：`https://github.com/xpzouying/xiaohongshu-mcp`；核对固定版本 `7f0fe84a319b66d4226d9a71373406b663ffe67c` 的 `browser/browser.go`、`xiaohongshu/login.go`、`xiaohongshu/search.go`、`xiaohongshu/feed_detail.go`、`mcp_server.go` 和 `middleware.go`，不声称该版本是所有部署的版本。
- [M1] Lenovo 官方系列规格示例：`https://psref.lenovo.com/syspool/Sys/PDF/Lenovo/Lenovo_V15_G4_AMN/Lenovo_V15_G4_AMN_Spec.pdf`。仅说明系列内存在不同配置，不把它直接绑定到上次 Shop 候选。

本次直接下载的 Shop 文档、eBay 要求/OAS、京东官方 JSON 副本位于 `.data/research-2026-12-23/`。这些是公开资料调查副本，不是商品联调回执，不包含新生成的平台或模型凭证。
