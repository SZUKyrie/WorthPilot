# 真实目录与有界 Agent

日期：2026-12-23。这里的“真实”只对应实际网络结果，不代表已经完成全部 M2/M3。

**版本说明**：以下动作循环和 4 次模型验收是历史 `action_loop` 引擎。现在默认 `dag` 已实现 Ref、并发、局部重规划与复用；新独立验收使用真实模型生成 Ref 计划并读取 Shop，但仅部分链路验证，严格验收未全通过。不能复用旧回执作新版证明。具体新回执、额度与测试事故见 `testing.md`。`scripts/live-acceptance.py` 显式固定旧引擎，且原授权账本已耗尽；新脚本为 `scripts/dag-live-acceptance.py`，本批授权也已保守封存，不应重复运行或清除账本。

## 实现

- `backend/src/worthpilot/shop.py` 调用固定的 `https://mcp.shop.com/`，仅开放 `search_catalog` / `get_product`，不加载购物车、支付、checkout 工具，不抓取商家网页。
- Shop 匿名查询不需要 token。显式美国市场 `SHOP_US` / `USD`，不是中国电商平台，也不代表可以买到并寄往中国。
- 每次搜索最多 6 个商品，每件商品最多检查返回的前 12 个变体，按可售、规格完整、价格顺序选择**一个**具体 SKU；不做跨变体字段拼接。模型每次最多选择 4 个商品读取。
- 美元 minor units 用 Decimal 除以 100；只使用具体变体规格选项或说明中明确带标签的容量。标题与产品选项全集不是具体配置证据。冲突字段保持未知。商家声明不是独立测评。
- 链接必须是返回商家的 HTTPS 产品路径，带匹配的 variant 参数，去掉追踪参数。不将商品链接用于服务器抓取。
- Agent 在 LangGraph 中循环：模型规划结构化动作 → 本地边界校验 → 工具取证 / Decimal 硬条件核验 → 模型观察结果并选择补查或结束。模型不得生成商品事实或修改硬条件。最终推荐 ID 和证据引用必须精确对应通过的比较结果。
- 每次运行最多 4 次模型调用，每次输出最多 1024 tokens，SDK 零重试；最多 12 次数据工具尝试（包括有限网络重试），整体 120 秒。实际 token 用量写入持久化事件；费用未知，不按 token 猜金额。
- 模型中途失败时保留已保存证据但不发布脚本冒充的推荐；配置、数据或模型失败都不切回 demo。
- 模型使用独立 Responses 请求发送有限观察数据，`store=false`；不依赖 `previous_response_id` 或原生 `function_call_output`。这不是调用 Codex CLI，也不共享当前聊天历史。

## 网关配置与授权

本机 `.env` 已选择 live/live + Shop；`WP_CODEX_CONFIG` 显式指向本机选中的 Codex TOML。仅读取选择的 provider、base URL、部署 ID、Responses 协议和凭证**环境变量名**；不扫描其他配置、不读认证文件、不复制 token 到项目。

此前 4 次协议探测后，用户又批准一次最多 4 次请求的完整验收。该验收已成功执行真实 API 提交、独立 worker、Responses Agent 与 Shop 目录，并保存回执。当前本机 `.env` 已设置 `WP_ALLOW_MODEL_CALLS=true`，数据目录指向 `.data/live-acceptance`，方便直接查看验收报告。新的界面提交会产生新的模型请求，不属于已完成测试的累计 4 次预算。

经操作者另行确认允许新请求后，在 API / worker 启动终端均设置：

```bash
export WP_ALLOW_MODEL_CALLS=true
bash scripts/dev.sh api
```

另一终端同样设置后启动 `bash scripts/dev.sh worker`，第三终端启动 `bash scripts/dev.sh frontend`。也可在本机 `.env` 显式设置该开关；每次新运行有独立预算，**不是项目累计付费上限**。凭证必须已存在于启动进程的环境，不要求用户贴到聊天或代码。独立终端缺少凭证时 capabilities 会显示阻塞。

仅验证真实商品目录、不调用模型：

```bash
backend/.venv/bin/python scripts/shop-smoke.py
```

## 实际验证记录

- `.data/gateway-probe.json`：4 次真实 Responses 请求。文本、strict schema、工具选择成功；工具回传 HTTP 400，具体原因未知。前三次网关报告总 token 分别为 30 / 70 / 166；失败请求用量未知。
- `.data/shop-smoke.json`：本次实际执行 3 次目录调用，搜索得到 6 个商品，读取 2 个商品的具体 SKU，结果 passed，模型调用 **0**。只保存有限事实和规格摘录，没有原始大段商家描述。
- 实测可见具体 SKU、商家、标价、可售状态与来源链接；缺少明确 RAM 证据的商品仍然 unknown，而不是从标题补成 16GB。
- Responses SDK 请求构造、观察循环、越界动作、注入边界、商家链接、费用未知等自动化测试使用 **MockTransport / 合成动作**，不是线上模型报告。
- **完整真实闭环已实测通过**：`.data/live-acceptance/receipt.json` 记录 API → 独立 worker → 4 次真实模型调用 → 8 次实际工具尝试 → 持久化报告，网关报告总 token 为 12514，费用未知。报告状态 `partial`：4 条商品证据中 2 条通过、2 条规格未知；另有来源错误明确列在限制中。没有把来源失败改成模拟结果。
- 验收脚本 `scripts/live-acceptance.py --allow-model-requests 4` 对该次验收累计授权计数，预算已用完后再次运行会拒绝，不会自动追加模型调用。验收数据库、事件、检查点以及报告保留在 `.data/live-acceptance`。回执不是对任何商家或低价真实性的背书。

## 数据与隐私边界

本地仅保存选中 SKU 的小量事实与规格摘录，报价有效期 15 分钟；Shop / JD 真实运行以及启用了体验补充的真实运行，其报告、证据及检查点在最后更新时间超过 24 小时且运行终止后，由 API 启动 / worker 每分钟清理。UI 的“清除本会话”可立即删除该会话。离线备份和手工诊断回执不受后台清理，使用者应按需删除 `.data/shop-smoke.json` 等文件；不保证磁盘安全擦除。

官方公开匿名读取能力不自动等于长期缓存、二次分发、商业使用授权。本实现是本地、短期、只读研究；未声称取得长期数据库再发布权。正式商业化、多用户或长期保留前仍需核实相应条款。

发送到模型的是结构化需求、候选与核验证据；不发送 token 或原始商家 HTML。不启用 LangSmith tracing，不上传数据库。用户用途文本会发送到配置的网关，请勿输入敏感资料。

## 仍未完成

无第二独立规格来源；不证明重量、续航、性能或商家可靠性。运费、税费、其他费用未知，因此当前目录通常不能满足“全部费用已确认”的推荐口径。新需求创建新 revision 后完整重跑。购物对话的模型硬条件抽取已在离线测试中以 MockTransport 替身验证，未单独做 live 模型抽取验收；live Shop 详情不返回品牌字段，品牌条件在缺少品牌证据时记为 unknown。

京东和小红书的协议与授权边界分别见 `jd-integration.md`、`xiaohongshu-integration.md`。界面支持 Shop / eBay / JD 的独立市场选择与小红书体验开关；不会因为 Shop 实测成功就把其他来源标成已联调。京东 / eBay 凭证及已登录小红书 MCP 属于独立外部前提，不能复用模型网关 token。

## 官方参考

- `https://shopify.dev/docs/agents/shop-mcp.md`
- `https://shop.dev/docs/quickstart`
- `https://shop.dev/docs/tools.md`
- `https://shop.dev/docs/search.md`
- `https://developers.openai.com/api/docs/guides/structured-outputs`

公开 Shop 文档的本地调查副本位于 `.tools/references/`；代码使用协议版本 `2026-07-28`。若服务改变契约，测试与实际请求应失败并暴露边界，不凭模型猜接口。
