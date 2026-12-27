# WorthPilot

**A shopping research agent for products and merchandise—not a computer-only platform.** The interface is English and product-agnostic. Laptop research is the currently implemented category; other categories require their own data and validation support and are not presented as available. Original source text and historical records retain their original language.

有证据、有约束、可追溯的购物决策工作台。当前默认是 **受校验动态 DAG + Ref + 有限并发 + Reviewer / 局部重规划 + EvidenceStore + 可管理的跨会话偏好**，不是只包装一次模型问答。支持正式账号与数据隔离、记忆中心、价格观察与通知、购物对话、授权记录与数据导出／删除；默认本地运行，不自动购物。

本机 `.env` 选择 **live 商品数据 + live 模型**。新版 DAG 已于 2026-12-23 真实执行：Wanqing 生成带 Ref 的 8 节点计划，Shop 调用 8 次，取得 3 条真实证据；2 次模型请求共 7,687 tokens。**本次不是全通过**：部分详情失败，3 个候选均证据不足，模型 Reviewer 主动停止、无推荐，最终仅规则核验通过，没有追加 LLM 审计。严格验收 8 项中通过 7 项，回执 `.data/dag-live-acceptance/receipt.json` 保留失败状态。历史动作循环回执另存 `.data/live-acceptance/receipt.json`，不混为新版验收。eBay、京东、小红书仍有独立授权阻塞。详见 `docs/testing.md`。

## 已实现

- React / TypeScript / Ant Design 英文工作台：面向全品类的产品定位，显式区分当前已支持的笔记本品类与尚未接入的其他商品；结果优先的单列界面、简化需求与高级筛选、可折叠工作流程、独立模式标签、证据与版本历史。
- 五个工作区页面：Research（研究台，默认）、Chat（购物对话）、Price watches（价格观察）、Memory（记忆中心）、Account（账号与授权）。侧边栏按需加载，未打开页面不发请求。
- 正式账号：注册、登录、登出、显示名、设备 token（Bearer）与设备撤销；每个账号的会话、偏好、记忆、授权与观察任务完全隔离。`WP_REQUIRE_AUTH=true` 时匿名请求一律 401。密码只存哈希，token 只存哈希，不写入日志。
- 账号与隐私：导出个人数据（`GET /account/export`）、删除账号（`DELETE /account`，级联删除会话、运行、偏好、记忆、观察任务）、关闭长期记忆个性化（同时清空记忆）。
- 记忆中心：只保存长期有价值的信息；用户可查看、搜索回忆、新增、确认待确认项、修改、删除、一键清空。推断偏好标记来源与置信度，重要偏好进入待确认状态。
- 价格观察与通知：按来源、商品与市场／币种创建目标价，暂停／恢复／取消、修改目标价；worker 定时检查并产生通知。`WP_WATCH_INTERVAL_SECONDS` 控制检查间隔（默认 60 秒）。
- 购物对话：在会话中发送消息，得到澄清提问、研究任务或授权请求；可从消息中抽取预算、用途、内存／存储下限、成色与品牌条件并合入草稿（live 模型抽取，scripted 规则保底，模型失败回退规则）；可取消运行、打开研究视图、查看会话历史；发送失败可重试并恢复输入。
- 小红书研究（F3，已实现基础版本，离线测试通过、未真实联网验证）：用户先同意才查，走本地小红书 MCP + 已登录状态；只读公开笔记，不代登录、不扫码、不绕过登录/验证码/风控，不读其他项目凭证。
- 京东浏览器兜底（F5，已实现基础版本，离线测试通过、未真实联网验证）：官方 JD API 未配置时，用户明确同意后使用专用浏览器 profile + 京东登录态，只读搜索页展示价（非券后价/最终价、非京东官方 API）；低频、缓存、串行、遇到验证码/风控立即停止；用户拒绝即停止，不使用任何其他自动入口。
- 授权记录：按会话查看授权请求，允许／拒绝／撤销；授权决定记录来源与时间。
- 可观测性：请求日志自动脱敏（不记录密钥、cookie、密码、Authorization 头），计数器、耗时与告警阈值（`GET /metrics`、`/health` 域内告警），熔断器保护外部依赖。
- 对比结果展示联盟披露文字（`affiliate_disclosure`）。
- FastAPI API + 独立 worker；SQLite 持久化队列、原子领取、幂等提交、revision 检查、共享调用计数。
- LangGraph 管理 plan / execute / review / publish；模型输出严格 Schema 的工具图，服务端检查白名单、参数、依赖、环和 Ref，拓扑分层最多 3 路并发。
- 已落库的只读步骤按作用域、实现版本、参数、依赖指纹和有效期复用；上游变化使后代失效。真实来源缓存默认关闭，须另行确认来源许可。
- 最多 3 次评审、2 次重规划；模型默认 4 次、工具默认 12 次，实际外部重试也计数。重复失败、无进展、授权问题明确停止或等待用户。
- EvidenceStore 裁剪观察并标记外部文本；最终回答做模型核验，模型异常／预算不足时明确使用确定性核验，确定性失败绝不发布。
- 用户显式确认保存、应用、删除跨会话软偏好；默认独立 SQLite，可选 MySQL（尚未真实 MySQL 联调）。不从用途推断长期记忆、不覆盖硬约束。长期记忆与偏好分开保存，记忆不跨账号共享。
- 预算标价／全部费用分离；费用未知不补零，具体变体与成色不混比。模型不能编造价格、规格、链接或放宽条件。
- Shop 官方匿名只读目录适配器已真实验证；eBay 适配器仍缺 token、未线上验证。demo fixture 仅在显式选择 demo 时使用。
- 基础取消、防迟到发布、SSE 游标补取。worker 崩溃或重启后，遗留的 running 任务立即重新排队并从检查点续跑，不重复已完成的步骤、不重置预算；同一任务自动续跑最多 3 次，仍反复中断则标记失败（`worker_interrupted`）。worker 领取任务与价格观察检查覆盖所有账号。

## 启动

需要 Node.js **22.12+**、Python 引导环境和软件包下载网络。setup 使用 uv 管理项目内 Python **3.12**；不会购买服务、申请权限或创建 Git 提交。

```bash
cd /Users/heyanhong/Develop/WorthPilot
bash scripts/setup.sh
```

本机依赖已经安装，已启用真实模型调用并保留验收会话。真实 Agent 仍需要启动环境中存在网关引用的凭证；API 和 worker 的配置必须一致。每次新提交最多调用 4 次模型，不自动下单。使用三个终端：

已有数据库升级前先确认没有活动任务、停止本项目 API/worker，再执行 `backend/.venv/bin/python -m worthpilot.worker --migrate`。本机本次已迁移并重启，旧报告不补造 DAG 记录。

```bash
bash scripts/dev.sh api       # 127.0.0.1:8000
bash scripts/dev.sh worker    # 独立持久化任务执行器
bash scripts/dev.sh frontend  # 127.0.0.1:5173
```

浏览器打开 `http://127.0.0.1:5173`，点击「填入示例需求」→「开始有据选购」。缺少凭证或授权时会明确阻塞，无假推荐。如长期显示「等待 worker」，检查第二个进程。健康接口仅检查 API / 数据库，不伪装 worker 在线探测。

默认匿名可用（演示模式）。需要强制登录时，在 API 与 worker 的 `.env` 中设置 `WP_REQUIRE_AUTH=true`，然后在侧边栏 Account 页注册账号；之后的请求需带 `Authorization: Bearer <token>`。价格观察的定时检查由 worker 执行，间隔由 `WP_WATCH_INTERVAL_SECONDS` 控制（默认 60 秒）。`GET /api/v1/metrics` 返回计数器、耗时与告警。

本次开发已安装的环境可直接使用以上三个启动命令。`backend/uv.lock`、`frontend/package-lock.json` 锁定依赖；`.tools/`、`.data/`、`.venv/`、`.env` 和截图等运行产物不进版本控制。

## 验证

```bash
backend/.venv/bin/pytest -q backend/tests
backend/.venv/bin/ruff check backend
backend/.venv/bin/ruff format --check backend
npm --prefix frontend run test
npm --prefix frontend run build
PLAYWRIGHT_BROWSERS_PATH="$PWD/.tools/browsers" frontend/node_modules/.bin/playwright install chromium
PLAYWRIGHT_BROWSERS_PATH="$PWD/.tools/browsers" npm --prefix frontend run test:e2e
```

浏览器测试自动启动单独的 API、worker 与 Vite，使用 `.data/e2e`，仅监听回环地址；测试默认不访问真实商品或模型 API。真实执行结果及覆盖范围见 `docs/testing.md`。

## 两个独立模式

复制 `.env.example` 为项目根目录 `.env` 并在本地编辑，**不要把凭证发到聊天、前端或仓库**。改变模式后需同时重启 API 和 worker；已排队任务保留原模式，模式冲突会阻断。

| 数据 | 模型 | 含义 |
| --- | --- | --- |
| demo | scripted | 显式离线演示；无凭证，真实工具处理虚构 fixture，固定规则排序 |
| demo | live | 实际 Agent 处理虚构商品，不能声称真实购物数据 |
| live | scripted | 真实 Shop / 授权 eBay 数据 + 确定性排序；不声称调用了模型 |
| live | live | 两组配置门槛都必须满足；任一失败都不静默降级为 demo/scripted |

实际网关：`WP_MODEL_PROVIDER=wanqing`、`WP_CODEX_CONFIG` 指定当前 Codex 配置路径，从被选 provider 获取 Responses 端点、部署模型和凭证环境变量名。不输出、复制凭证。`WP_ALLOW_MODEL_CALLS=true` 是显式允许新运行可能收费的调用；每次运行最多 4 个模型请求，零自动重试。也支持显式 `WP_MODEL_NAME` / `WP_MODEL_BASE_URL` / `WP_MODEL_API_KEY_ENV` 配置。详情见 `docs/live-integration.md`。

真实目录：`WP_DATA_MODE=live`、`WP_LIVE_SOURCE=shop`、`WP_ALLOW_SHOP_CALLS=true`。不需要电商 token；只读搜索和详情。可运行 `backend/.venv/bin/python scripts/shop-smoke.py` 单独验数据，这不会调用模型。

实际 eBay：设置 `WP_DATA_MODE=live`、`WP_LIVE_SOURCE=ebay`、`EBAY_ACCESS_TOKEN`（或改设 `EBAY_CLIENT_ID` + `EBAY_CLIENT_SECRET` 自动换取应用 token）、`WP_EBAY_ENVIRONMENT=production` 或 `sandbox`，并确认 `WP_EBAY_ACCESS_APPROVED=true`、`WP_EBAY_STORAGE_APPROVED=true`、`WP_ALLOW_EBAY_CALLS=true`。这些开关是**操作者确认**，不是平台批准证明；应用 token 的 scope 与环境必须正确。详情见 `docs/data-sources.md`。

补充来源（均未真实联调，需各自凭证与三个确认开关，见 `.env.example`）：`WP_LIVE_SOURCE=bestbuy`（Best Buy Products API，`BESTBUY_US` / USD，`BESTBUY_API_KEY`）、`WP_LIVE_SOURCE=pdd`（拼多多 DDK，`PDD_CN` / CNY，`PDD_CLIENT_ID` + `PDD_CLIENT_SECRET`，实验性）、`WP_LIVE_SOURCE=taobao`（淘宝联盟，`TAOBAO_CN` / CNY，`TAOBAO_APP_KEY` + `TAOBAO_APP_SECRET` + `TAOBAO_ADZONE_ID`，实验性）。

## 明确未实现

尚未实现同一 run 的授权恢复、商家信誉验证。澄清／授权等待后须显式提交新 revision，预算独立；符合条件的已落库证据可复用。购物对话可从自然语言抽取预算、用途、内存／存储下限、成色、品牌偏好与排除项并合入草稿；模型模式（live）下由模型抽取并校验，scripted 模式使用规则保底，模型失败时回退规则，不丢上下文。结构化表单仍是硬条件的可编辑依据，表单提交不含对话中抽取的品牌字段。MySQL 为可选后端、未做真实实例验收；真实平台状态见逐项清单。

M3 的完整故障矩阵和生产级可靠性未交付；取消会阻止迟到写入，但不保证撤回已经到达平台的请求。已有 revision、SSE 和测试不代表整个 M3 完成。无第二真实规格来源、交易动作或公网部署。

价格观察依赖 worker 的定时检查；商品来源未授权或网络失败时只记录错误，不伪造价格。购物对话不保存逐轮对话文本，只保留其产生的运行与会话记录。

## 相关接口

| 范围 | 接口 |
| --- | --- |
| 账号 | `POST /auth/register`、`POST /auth/login`、`POST /auth/logout`、`GET /auth/me`、`PATCH /auth/profile`、`POST /auth/personalization`、`GET /auth/devices`、`DELETE /auth/devices/{token_id}` |
| 数据控制 | `GET /account/export`、`DELETE /account` |
| 记忆 | `GET /memories`、`GET /memories/recall`、`POST /memories`、`POST /memories/{id}/confirm`、`PATCH /memories/{id}`、`DELETE /memories/{id}`、`DELETE /memories` |
| 授权 | `GET /sessions/{id}/consents`、`POST /consents/{id}/decision`、`POST /consents/{id}/revoke` |
| 价格观察 | `GET /watches`、`POST /watches`、`PATCH /watches/{id}`、`POST /watches/{id}/pause|resume|cancel`、`GET /notifications`、`GET /watches/{id}/notifications` |
| 对话 | `POST /sessions/{id}/messages`、`POST /runs/{id}/cancel` |

## 文档

- `docs/ui-redesign.md`：Agent UI 官方开源参考、结果优先布局与渐进展开设计。
- `docs/decisions/0004-product-scope-and-english.md`：全品类产品定位、英文界面与已支持品类的边界。
- `docs/dag-executor.md`：DAG、Ref、执行、缓存失效与持久化接口说明。
- `docs/evidence-store.md`：裁剪后的证据视图和模型/确定性回答审核。
- `docs/preferences.md`：显式偏好管理、SQLite / 可选 MySQL 配置与隔离边界。

- `docs/implementation-plan.md`：里程碑与验收边界。
- `docs/architecture.md`：数据流、API、领域契约、进程和状态职责。
- `docs/data-sources.md`：官方依据、权限、字段限制、保存策略、真实联调状态。
- `docs/multi-source-operations.md`：真实验收回执，eBay / 京东 / 小红书的独立授权与配置步骤。
- `docs/dependencies.md`：选型、兼容与安全修复记录。
- `docs/demo-guide.md`：正常／修改／失败／证据不足／取消与中断脚本。
- `docs/operations.md`：配置、备份、清理与恢复。
- `docs/decisions/0001-m0-m1.md`：重要架构决策与范围调整。

原始 `DEVELOPMENT_PROMPT.md` 保留不变。源码已公开托管在 GitHub：<https://github.com/SZUKyrie/WorthPilot>；`.env`、`.data/`、`.tools/`、`.venv/` 等运行产物和凭证不上传。

配套材料：`docs/feature-parity.md`（五项能力对照）、`docs/core-walkthrough.md`（核心代码讲解）、`docs/interview-notes.md`（有依据的面试材料）、`docs/decisions/0003-dag-and-memory.md`（DAG 与记忆取舍）。均已落盘，真实联调不足明确列出。

本批真实调用核账：正式验收完成 2 次；随后新增测试隔离失误触发 1 次 Planner 尝试，已立即中断，未取得用量、未调用商品工具。共记录 3 次模型尝试，没有超过本批 4 次上限；剩余授权已保守封存，不再调用。事故、修复及账本说明见 `docs/testing.md`，不将这次测试误调用列为通过。
