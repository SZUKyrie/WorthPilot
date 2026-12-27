# 数据源、权限与真实性

核对日期：**2026-12-23**。官方页面核对 ≠ 应用授权成功 ≠ 真实接口联调。

## 能力矩阵

| 来源 | 已实现 | 权限与运行前提 | 真实联调 |
| --- | --- | --- | --- |
| synthetic_catalog | 搜索、逐条详情、证据、故障注入 | 无网络、无凭证；6 条自行构造 CC0 fixture | 不适用，真实执行的是本地读取 |
| eBay Browse | 固定域名 HTTP、search / getItem、规范化、限额、错误分类、合同测试 | 正确环境的应用 access token、必要 scope、访问批准、数据保存确认、显式启用 | **blocked / not_verified**；未发真实 API 请求 |
| 第二规格来源 | 未实现 | 授权和具体资料尚未提供 | 未接入，不宣传多源 |
| Shop MCP | 官方匿名目录 search_catalog / get_product、具体 SKU 与规格证据、确定性核验 | 显式启用只读调用；当前仅美国 / USD | **搜索及 SKU 详情已实测**；见 `live-integration.md` |
| 京东联盟 | 官方签名、sceneId=2 精确 SKU 查询、CNY 标价，规格保持未知 | 应用及特定场景权限、凭证、保存确认 | **blocked / 未真实联调**；64 项离线 adapter 合同测试通过 |
| Best Buy Products API | 开发者 key、search + 精确 SKU 详情、结构化 details 规格、USD 标价 | 开发者 key、访问与保存确认、显式启用 | **blocked / 未真实联调**；离线 adapter 合同测试通过 |
| 拼多多 DDK（实验性） | 官方 MD5 签名、goods.search + goods.detail（goods_sign）、分转元 CNY 标价 | 多多进宝 client_id / secret、访问与保存确认、显式启用 | **blocked / 未真实联调**；离线 adapter 合同测试通过 |
| 淘宝联盟（实验性） | 官方 MD5 签名、material.optional + item.info.get、CNY zk_final_price | app_key / app_secret / adzone_id、访问与保存确认、显式启用 | **blocked / 未真实联调**；离线 adapter 合同测试通过 |
| 小红书 MCP | 只读登录检查、公开笔记搜索/短摘录、隐私过滤；不影响商品硬条件 | 用户控制且已登录的兼容 MCP、访问与短摘录保存确认 | **blocked / 未真实联调**；65 项离线 adapter 合同测试通过 |
| Wanqing Responses（模型，不是商品来源） | 严格结构化动作、LangGraph 观察循环、范围校验、token 用量事件 | 显式配置路径 / 凭证环境变量，允许费用 | 新结构化动作 Agent + Shop 已真实验收，4 次模型 / 8 次工具，partial 报告；早期原生回传 400 路径未使用 |

早期调查只查了 OpenAI/eBay 环境变量，因此遗漏现有 Wanqing 网关。后续已使用显式配置引用的凭证完成 4 次授权探测；未输出或复制凭证。eBay token 仍未提供。没有替用户注册应用、申请权限或确认条款。Shop 的字段、短期保留与实测边界以 `live-integration.md` 为准。

## 新增来源的保守归一化

- **Best Buy Products API**（`BESTBUY_US` / USD）：仅 `salePrice` 标价；`priceRestriction` 非空（MAP/ICR）时价格不可核验，返回 `evidence_insufficient`。RAM / 存储先读结构化 `details`，缺失时才从商品名回退；冲突值保持未知。
- **拼多多 DDK**（`PDD_CN` / CNY，实验性）：价格用 `min_group_price`（分）换算为元，不扣减优惠或补贴。商品 identity 用 `goods_sign`，详情必须精确匹配。标题仅为线索，RAM / 存储只读显式标签（如 `16GB内存`、`512GB固态`）或显式 `16G+512G` 组合，冲突值保持未知。
- **淘宝联盟**（`TAOBAO_CN` / CNY，实验性）：价格用 `zk_final_price`，不扣减优惠券。identity 用数字 `num_iid`，详情必须精确匹配。规格读取规则与拼多多相同。
- 这三个来源都复用相同的申请前检查（显式允许调用、访问确认、保存确认、凭证齐全），凭证明文不进入公开输出、证据或日志；响应大小、JSON 深度、重定向与错误文本均按既有边界处理。尚未做真实联调，状态为 blocked / not_verified。

## eBay 官方依据

- Buy API 访问要求：`https://developer.ebay.com/api-docs/buy/buy-requirements.html`。生产访问受申请、业务资格、协议与审核流程约束，不承诺注册开发者账号即有生产权限；应用的实际流程以平台针对该应用的确认结果为准。
- Browse 总览：`https://developer.ebay.com/api-docs/buy/browse/basics/overview.html`。
- 官方 OpenAPI：`https://developer.ebay.com/api-docs/master/buy/browse/openapi/3/buy_browse_v1_oas3.json`，本次核对 `openapi=3.0.0`、接口 `v1.20.4`；明确验证 `GET /item_summary/search`、`GET /item/{item_id}`、`X-EBAY-C-MARKETPLACE-ID`、`https://api.ebay.com/oauth/api_scope`、`itemSummaries`、`localizedAspects`、`itemWebUrl` 等字段。
- 方法页：`https://developer.ebay.com/api-docs/buy/browse/resources/item_summary/methods/search.html` 与 `https://developer.ebay.com/api-docs/buy/browse/resources/item/methods/getItem.html`。无 `.html` 的路径在本环境返回 403，方法契约使用可下载的官方 OpenAPI 交叉核对，不把失败页面当作接口测试。
- 市场支持：`https://developer.ebay.com/api-docs/buy/ref-marketplace-supported.html`；M1 只实现表中美国市场 Browse 范围，不把中文界面当作中国市场或人民币。
- 额度入口：`https://developer.ebay.com/develop/api/buy/api_call_limits`。平台额度依应用和方法确认；本地 12 次尝试 / 单页 6 条是本项目安全上限，不是平台授予额度。429 明确分类并遵守可解析的 Retry-After，不绕过限额。
- API License Agreement 官方入口：`https://developer.ebay.com/join/api-license-agreement`。本次未获得针对当前应用的数据保存许可或完成完整法律条款审查，因此保留保存权限阻塞，不宣称缓存或永久保存符合所有条款。

## 实现范围与保守归一化

- 请求固定为 `q=laptop`、`buyingOptions:{FIXED_PRICE}`，单页最多 6 条，不承诺结果覆盖所有笔记本或全市场最优。
- 搜索只返回后续详情允许访问的 ID。详情必须匹配 itemId，固定价格；变体 ID 保留原具体 identity，无法取得为 null。不按标题猜 CPU、RAM、存储、续航、重量或性能。
- RAM / SSD / hard-drive capacity 仅从明确的 `localizedAspects` 名值读取；复合或歧义规格保持未知，TB 转换明确采用十进制 1000 GB。未做跨源型号合并。
- 成色只映射已明确识别的 ID；其他为 unknown。模型不会把二手当全新。
- M1 没有收货位置与税费上下文，因此 **live 运费、税费和其他费用全部保持未知**，不把 shippingOptions 中的估算当作对用户有效的到手价。也不保证库存、可送达或可购买状态；原商品页面才是后续核对入口。
- `market` 是此次明确请求的销售市场上下文，不推断卖家所在地。币种取真实字段，非 USD 报价不能通过本任务币种约束或参与跨币种排序。
- 错误不保存服务商原始异常文本、请求头或 token。未使用未授权抓取、登录绕过、反爬规避或任意 URL 访问。

## 保存与清理

demo 允许本地保留合成事实和任务历史。live 默认因缺少 `WP_EBAY_STORAGE_APPROVED` 而阻塞；操作者必须先确认当前许可允许保存本应用的最小事实及副本，并自行设定符合许可的清理周期。若不能确认，不能启用 live。

批准后只保存归一化身份、公开规格、报价元数据、必要链接、时间、事实摘要；**不保存完整 HTTP 响应、卖家描述、用户评论、Cookie 或凭证**。LangGraph 检查点也含有限事实视图，因此与业务库一起纳入保留与备份约束。

15 分钟证据有效期不等于保存期限；目前没有自动按平台授权期限删除的后台任务。默认本地历史保留至用户明确清除，仅适用于 demo。对 live，若授权要求自动 TTL 删除而人工清理不够，必须继续阻断，先实现对应策略。清除／备份见 `docs/operations.md`。

## 不得混淆的验证结果

测试里的 eBay 响应与 OpenAI 返回均由测试代码构造并明确命名 synthetic / contract-test；没有实测生产／沙箱搜索、详情、配置覆盖率、token 用量或付费成本。应用配置齐全时只显示 configured / not_verified；只有当前任务实际收到模型结果，才记录 `model_succeeded` 事件。不得据此把 demo 商品说成实时商品。
