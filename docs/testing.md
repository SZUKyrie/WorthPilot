# 测试记录

执行日期：2026-12-23。环境：macOS arm64，项目内 Python 3.12.16，Node 24.14.0。修复后的默认测试使用临时或独立本地数据库，不调用真实商品或付费模型接口。本轮曾发生测试隔离失误，实际用量与修复单独记录，不隐去误调用。

## 覆盖边界

- 领域：Decimal、币种、未知费用、成色、变体、过期证据、偏好排序、缺关键参数澄清。
- 仓储：持久化、原子领取与预算、重复提交、revision、迟到写、owner 隔离、删除与中断状态。
- 固定流程：实际 fixture 工具读取、事件顺序、证据先存再比、SQLite 检查点、完整重跑、来源失败／部分／过期／空结果、预算耗尽。
- 回答核验：篡改价格、规格、链接、推荐范围、owner 或核验状态均拒绝。
- eBay 合同：合成响应 + MockTransport，身份、变体、明确规格、缺字段、授权、限流、超时、响应大小／深度、不跟随重定向、链接白名单。
- 模型合同：OpenAI Responses SDK 的 MockTransport 流式 strict JSON 动作、LangGraph 观察循环、预算耗尽、取消、非法 ID、凭证引用；模型失败保留证据但不发布伪造报告。
- Shop 合同：匿名 JSON-RPC 搜索/详情、金额单位、具体 SKU、链接边界、描述容量冲突、异常响应、live 数据与 Agent 集成（离线替身）、24 小时清理。
- API：创建／查询／取消／清除、幂等／版本冲突、配置阻塞、SSE 游标、请求来源与大小边界、错误不回显敏感输入。
- 前端：独立模式、未知费用与无推荐、证据详情、取消／阻塞标签、必填条件、条件编辑。
- 浏览器：真实页面 → 本地 API → 独立 worker → fixture 工具 → 比较与证据；修改条件与历史；总费用未知；移动端。
- DAG：动态计划合同、Ref、依赖/环、参数二次校验、拓扑分层并发、依赖失败与兄弟保留、共享预算、作用域/TTL/版本失效、跨 revision 复用。
- Reviewer / 回答审核：局部补查、独立轮次预算、无进展/重复失败停止、授权与澄清等待；模型与确定性核验、缺少 completed 的响应流安全处理、停止后不追加模型审核。
- 偏好：持久化、用户/品类隔离、显式确认与应用、并发版本冲突、删除墓碑；MySQL 真实测试明确跳过。

未覆盖或未实现的能力不会列为通过：完整故障矩阵、公网部署。同一 run 的澄清／授权恢复、worker 重启后的检查点续跑（含跨账号任务与续跑次数上限）已实现并有离线测试。基础 SSE 游标与浏览器刷新不等于全面网络故障/浏览器重连压力测试。新版 DAG 已按用户新授权执行一轮真实验收，但不是全通过；不能拿历史动作循环验收顶替，结果见下文。

## 最终执行结果

以下命令已实际执行，不是预期结果：

| 检查 | 实际结果 |
| --- | --- |
| `WP_RUN_LIVE_TESTS=0 WP_RUN_MYSQL_PREFERENCES_TESTS=0 backend/.venv/bin/pytest backend/tests -q` | **740 passed, 3 skipped**，17.34 秒；两项真实连接与一项真实 MySQL smoke 跳过；这是隔离修复后的最终离线重跑 |
| `backend/.venv/bin/ruff check backend scripts/dag-live-acceptance.py` | **通过** |
| `backend/.venv/bin/ruff format --check backend scripts/dag-live-acceptance.py` | **通过**，45 个 Python 文件已格式化 |
| `npm --prefix frontend run test -- --reporter=dot --maxWorkers=1` | **66 passed**，6 个测试文件，26.74 秒；含新版失败回执与旧回执隔离、防伪通过和既有工作台回归 |
| `npm --prefix frontend run build` | **通过** TypeScript 与 Vite；保留一项大 chunk 体积提醒 |
| `PLAYWRIGHT_BROWSERS_PATH="$PWD/.tools/browsers" npm --prefix frontend run test:e2e` | **4 passed**，20.1 秒；Chromium + API + 独立 worker，无 API 替身；明确 demo/scripted/dag，含 7→0 复用与偏好保存/应用/删除 |
| `.tools/uv/bin/uv audit --project backend` | M0/M1 阶段历史记录：审计 69 个依赖包，无已知漏洞；本次增量未重跑审计 |
| `npm --prefix frontend audit --registry=https://registry.npmjs.org` | M0/M1 阶段历史记录：0 vulnerabilities；本次增量未重跑审计 |
| `.tools/uv/bin/uv lock --project backend --check --offline` | **通过**，71 个包，依赖锁与配置一致 |
| `bash -n scripts/setup.sh scripts/dev.sh scripts/e2e-backend.sh` | **通过** shell 语法检查 |
| 本地源代码与锁文件常见凭证模式扫描 | 历史记录：未匹配到真实密钥式内容；本次未重跑，不能视为完整安全审计 |

浏览器测试产生并人工查看了 `frontend/test-results/workbench-desktop.png` 与 `frontend/test-results/workbench-mobile.png`，这些是本地应用执行后的截图，非静态效果图；图片属于忽略的生成产物。移动端断言页面无横向溢出，比较宽表在自身容器中滚动。

新默认 DAG fixture 首次有 7 次工具尝试、0 次实际模型、6 条证据；仅改最低 RAM 后，复用搜索与详情，工具尝试为 0，比较重算。新 run 重建引用但不刷新采集时间。局部补查测试：详情暂时失败两次，首次共 8 次数据尝试，第二轮只补该详情 1 次，其余复用（总计 9 次）；不是线上平均收益。旧固定流程仍有明确配置的历史回归，不混为 DAG 验收。

取消/删除/新 revision 测试覆盖证据与执行记录迟到写。此次发现并修复：执行记录写事务缺少 BEGIN IMMEDIATE、停止后多余模型审核、SDK 对截断/失败响应流抛 RuntimeError 未归一化。首次失败记录没有记作成功，修复后重跑通过。

中间失败与处理：初版依赖的 aiosqlite / 检查点接口不兼容导致闭环失败，已通过版本修正回归；首次 SDK 合同测试的 HTTP client 替身不是合法类型，改成实际 AsyncClient 子类后通过；初次浏览器启动时浏览器包尚未下载完，3 项测试没有启动，下载后使用 Chromium channel 重新执行通过。没有把这些失败计作成功。

构建目前包含约 1.03 MB 未压缩主 JS chunk（gzip 约 332 KB），Vite 给出大于 500 KB 提醒；尚未做生产级分包或首屏性能优化。历史审计结果只代表当时数据库可识别的已知漏洞，不保证没有漏洞，本次未重跑依赖审计。

本轮增量重点：验收脚本判定/账本测试 22 项、回执安全读取测试 126 项均离线通过。并行跑浏览器和完整测试时，一项既有前端偏好测试触发 5 秒超时；没有放宽超时或修改其行为，单独重跑完整前端套件后 66 项通过，再运行构建通过。首次手写只读浏览器检查使用了错误的区域名称定位，修正为实际 `aria-label` 后通过，未改产品逻辑或触发真实任务。

## 真实连接

升级初期的本机 API 健康检查通过，默认 engine 为 dag，仍是 live/live；历史运行 engine 保留 action_loop。当时的只读 Chromium 检查成功打开旧报告与“新版 DAG 尚未真实联调”提示，0 个写请求、0 个页面异常，截图 `.data/live-acceptance/upgraded-readonly.png`。此后用户另行授权最多 4 次模型请求，执行了下面的独立新版验收；旧账本始终未重置。

### 新版 DAG：真实执行，但完整验收未通过

2026-12-23 10:08 UTC 起，实际执行 `backend/.venv/bin/python scripts/dag-live-acceptance.py --allow-model-requests 4`。脚本启动独立 API 与 worker，使用 `.data/dag-live-acceptance`；不覆盖旧数据、不修改 `.env`，不混入 fixture。

| 项目 | 本次实际结果 |
| --- | --- |
| 引擎、模式与来源 | `dag` / `live` 数据 / `live` 模型 / Shop 美国 USD |
| 模型 | 2 次请求：真实 Planner + Reviewer；输入 6,953、输出 734、合计 7,687 tokens；费用未知 |
| 动态计划 | `origin=model`，搜索 + 6 个详情 + 比较，共 8 节点；实际 Ref，不是模板降级 |
| 商品工具 | 8 次尝试，包括一次来源错误重试；详情 3 成功、3 失败 |
| 来源失败 | 两项 `parse_error`：无可核验的 USD 具体 SKU 与商家链接；一项 `unavailable`：工具返回错误，重试仍失败 |
| 证据与报告 | 3 条真实 Shop 证据；RAM/存储证据不足，3 项均 `unknown`；比较节点依赖失败，报告 `partial`，0 推荐 |
| Reviewer | 实际模型选择 `stop`，不放宽硬条件，不从标题猜配置 |
| 回答审计 | `rules_fallback` / `valid` / `model_not_requested`；遵守停止后不再发模型请求的边界 |
| 验收结论 | 8 项检查中 7 项通过，LLM 回答审计未完成，严格回执状态 `failed`，不能宣传完整验收通过 |

运行 ID：`568ebc7f-4f19-4081-8aca-c6c1670b08f5`。原始结构化回执在 `.data/dag-live-acceptance/receipt.json` 和 `receipt-001.json`，包含实际计划、步骤、复核、停止、审计、证据与用量；独立账本 `authorization.json` 第一项记正式验收 2 次已消耗。锁与先预留策略防并发/崩溃重置额度。

正式验收结束时尚余 2 次额度，不足以完整重跑 Planner + Reviewer + LLM 审计三个阶段，且真实来源的字段缺失不能用猜测修复。没有为了把验收变绿而放宽链接校验、强制模型推荐或在 `stop` 后继续调用。真实模型接入、动态规划与真实数据访问已有证据；稳定取得合格商品并完成 LLM 审计仍待后续验收。

### 测试隔离事故与核账

2026-12-23 10:11:56 UTC，新增“余量不足三次不得启动”回归测试时，保护分支补丁未匹配成功，但测试补丁成功写入；测试未先替换真实收集函数，错误启动了独立 API/worker。发现后立即中断测试并终止本次子进程，10:12:05 UTC 停止。数据库记录 1 次 Planner 尝试、0 次商品工具、没有已完成模型用量事件；这次不是测试通过或成功验收。中断不能保证撤回网关已收到的请求，token 与费用未知。

修复：补齐余量检查；测试模块自动禁止 `subprocess.run`、`subprocess.Popen` 和真实 HTTP client，另将该测试的 `collect` 替换为失败哨兵。既验证预算行为，也确保保护逻辑未来退化时测试只能失败、不会调用真实网关。原始事故数据库只读快照及脱敏说明保留在 `.data/dag-live-acceptance/test-isolation-incident.sqlite3` 与 `test-isolation-incident.json`。

本批总计 **2 次完成 + 1 次中断 = 3 次模型尝试**，没有超过用户批准的最多 4 次。共享账本第二项保守保留余下 2 次预留，合计预留 4；这不是声称实际调用 4 次，而是关闭剩余额度、防止继续触发。旧引擎账本与正式验收回执未改写。此后只执行有隔离的离线测试和本地只读检查，不再进行外部模型或商品调用。

### 本地只读展示复核

已使用真实前端和临时本地 API 读取新版独立验收库，不启动新 worker 或任务。浏览器将 GET 转发到该 API，不合成返回内容；所有写请求及外部浏览器网络请求均禁止。实际显示黄色“新版 DAG 已实测但未完整通过”、7/8、8 个模型计划节点、规则回退与零推荐；0 页面异常、0 写请求、0 外部浏览器请求。截图 `.data/dag-live-acceptance/read-only-workbench.png` 已查看，检查回执为 `read-only-ui.json`；它只是只读 UI 验证成功，不能覆盖真实验收的 `failed`。

检查用临时 API 已关闭。本机常驻 API / worker 仍使用原 `.data/live-acceptance`，旧会话完整保留，`.env` 未改；新 API 已重启，capabilities 真实返回 `dag_live_verification=incomplete`。原始需求文档哈希保持不变。

`backend/tests/test_live.py` 两个 smoke tests 默认 skipped，需要显式 `WP_RUN_LIVE_TESTS=1` 及各自配置、凭证和授权。eBay 仍未实测。早期 Wanqing 探测的原生工具回传 HTTP 400 原因仍未知；随后经用户额外授权，新的结构化动作 Agent 已真实端到端验证：4 次模型请求、8 次工具尝试、4 条商品证据、2 条通过、2 条未知，报告 partial，来源错误未隐藏。`.data/live-acceptance/receipt.json` 保留真实报告、用量和事件。

`scripts/shop-smoke.py` **真实联网**完成目录搜索 + 两个 SKU 读取：3 次数据调用、6 个搜索结果、0 次模型调用、passed；回执位于 `.data/shop-smoke.json`。随后使用真实运行的 API 和工作台，在 Chromium 中打开已有真实验收报告，确认两个主要候选、source 阻塞标签和过期提醒可见，并保存 `.data/live-acceptance/live-workbench.png`；该只读 UI 检查未触发模型请求。

最终 Shop 回归于 2026-12-23 08:57 UTC 再执行 3 次只读数据调用，仍为 passed、6 个搜索结果、0 次模型调用；更新后的字段范围解析回执保存于 `.data/live-acceptance/shop-smoke.json`。

京东 64 项、小红书 65 项适配器合同测试为离线 MockTransport 测试，不是两平台的真实授权或笔记/商品联调。整合测试另外覆盖按请求市场路由、JD/CNY 隔离、MCP HTTP 共用工具预算、缺少具体型号澄清、未配置/未登录体验源不造笔记且保留价格报告。平台凭证与已登录 MCP 仍是独立外部阻塞，见 `multi-source-operations.md`。

fixture / MockTransport 的返回值由项目自行构造，不能作为账号能力证明。没有宣称性能提升百分比、统计百分位、生产稳定性或节省费用。

## 2026-12-24：结果优先 UI 改版

本轮仅修改前端、前端测试与相关文档；未修改后端业务、平台权限或真实验收回执。参考来源与设计见 `ui-redesign.md`。

| 检查 | 本轮实际结果 |
| --- | --- |
| `npm --prefix frontend test -- --reporter=dot --maxWorkers=1` | **69 passed**，6 个文件，36.54 秒 |
| `npm --prefix frontend run test:e2e` | **7 passed**，36.2 秒；独立 demo/scripted/dag API、worker 与 Chromium |
| `npm --prefix frontend run build` | TypeScript + Vite 通过；仍有约 1.03 MB 主 JS 分包提示 |

覆盖：首次界面的能力说明与必要输入；高级筛选和来源面板可展开；隐藏字段验证失败时自动展开；结果在工作流程之前；工作流程默认折叠、切换 run 后重置、轮询不改变折叠选择；折叠操作不增加任务提交或工具/模型计数；键盘 Enter/Space 操作；错误、取消按钮和实际计数不随流程隐藏；有推荐时折叠完整比较，无推荐时保留原因可见；390px 移动端无页面横向溢出，宽表仅在自身容器滚动。既有证据、修改条件、历史与偏好保存/应用/清除流程通过。

实际浏览器截图已查看并复制到 `.data/ui-redesign/desktop-start.png`、`.data/ui-redesign/desktop-result.png`、`.data/ui-redesign/mobile-start.png`、`.data/ui-redesign/mobile-result.png`。均为明确标记的演示运行，不是真实商品联调截图。完整展开截图保留在 `frontend/test-results/`。

中间失败没有计作通过：首次浏览器运行缺少 Chromium，安装锁定版本的测试浏览器后重跑；新断言未考虑 Ant Design 必填星号进入可访问名称，已修正选择器；一次开发热更新打断轮询测试，源码稳定后完整重跑通过。偏好单测曾超过原 5 秒限时，改用对应 label 查询以避免反复遍历整页控件，没有放宽超时或删减行为断言，最终全套通过。既有 Ant Design 弃用提示仍存在。

本轮没有调用真实商品或付费模型，也没有重新执行后端全套测试；前文 2026-12-23 的后端结果与不完整真实 DAG 验收状态保持不变。

## 2026-12-24: Product-wide positioning and English interface

This later change corrects the computer-only branding without claiming unsupported categories work. Navigation, controls, dates, validation, newly generated reports, execution messages, and diagnostics are English. Original merchant content, user input, and historical persisted records are preserved. Project-authored demo display names are English and remain explicitly fictional.

| Check | Recorded result |
| --- | --- |
| Frontend `npm test -- --reporter=dot --maxWorkers=1` | **73 passed**, six files, 37.23 seconds |
| Frontend `npm run test:e2e` | **7 passed**, 36.6 seconds; isolated demo/scripted/dag API + worker + Chromium |
| Frontend `npm run build` | TypeScript and Vite passed; existing approximately 1.04 MB JS bundle warning remains |
| Backend tests with both real-test opt-ins disabled, `-m 'not live'` | **754 passed, 3 deselected**, 15.87 seconds |
| Backend opt-in guards, both opt-ins disabled, `-m live` | **3 skipped, 754 deselected**; no real dependency calls |
| Backend Ruff lint and format checks | Passed |

New checks cover generic product branding, disabled unsupported categories, English API-error fallback, en-US dates, English fresh demo reports and workflow narratives, unchanged original-language evidence, and unchanged historical reports. Required category submission remains `laptop`; the UI does not substitute another category silently. Fourteen backend localization regressions exercise both execution engines and protect original source/user text.

Desktop and mobile screenshots were inspected and retained in `.data/ui-english/desktop-start.png`, `.data/ui-english/desktop-result.png`, `.data/ui-english/mobile-start.png`, and `.data/ui-english/mobile-result.png`. These are labelled demo runs, not new real-source acceptance. Folding, cancellation, history, evidence, preference management, and mobile no-overflow checks remain green.

No real shopping calls, paid model calls, credential changes, historical-data rewriting, or production deployment occurred. Existing API/worker processes must be restarted to load backend message changes; existing reports remain in their original language. The incomplete historical live DAG acceptance is unchanged.

## 2026-12-26：worker 崩溃恢复与购物对话硬条件抽取

本轮完成两项：worker 崩溃后遗留的 running 任务重新排队并从检查点续跑（最多自动续跑 3 次，超限标记 `failed` / `worker_interrupted`；领取与回收覆盖所有账号）；购物对话抽取硬条件（预算、用途、内存／存储下限、成色、品牌偏好与排除项），live 且允许模型调用时由模型按严格 Schema 抽取并逐字段校验后叠加到规则结果，scripted 或模型被阻止时只用规则，模型失败回退规则（`rules_fallback`），不丢对话上下文。品牌条件写入 `ShoppingRequest` 并参与 `verification.compare`；无品牌证据记为 unknown。

| 检查 | 本轮实际结果 |
| --- | --- |
| `backend/.venv/bin/python -m pytest -q` | **1161 passed, 3 skipped**，27.53 秒（新增 `tests/test_chat_constraints.py` 34 项） |
| `backend/.venv/bin/python -m ruff check src tests` | 通过 |
| `backend/.venv/bin/python -m ruff format --check src tests` | 78 files already formatted |
| `npm --prefix frontend run test` | **86 passed**，7 个文件，34.84 秒 |
| `npm --prefix frontend run build` | TypeScript + Vite 通过；约 1.08 MB 主 JS 分包提示仍在 |

覆盖：规则解析内存／存储下限与越界值忽略、品牌包含／排除标记（中性提及忽略、后提者覆盖、最多 3 个）、成色（“不介意二手”→ any，“不要二手”→ new）、多轮合并累积与 `to_request` 合同默认值、分类为 shopping；模型路径以 monkeypatch `request_structured` 替身验证观察数据与提示词边界、字段清洗（非法品类／市场、NaN 预算、越界数值、品牌去重与截断、用法与偏好白名单）、市场推导币种、模型失败回退、非 live／未允许不调用、运行中事件循环兼容、聊天流程返回 `constraint_source`；`ChatConstraints` 拒绝额外字段；`ShoppingRequest` 品牌校验与 `compare` 的品牌／排除品牌三态检查。worker 恢复由 `tests/test_worker.py` 覆盖。

经用户明确同意，随后用真实额度做了 live 模型抽取验证：共 5 次模型调用（同一富文本消息 2 次、临时数据库两轮对话 2 次、单独检查模型原始输出 1 次），未启动 worker，没有商品调用，也没有产生未阻塞的 run。首次真实调用发现模型返回中文品牌别名（`联想`／`宏碁`）与规则层英文规范名（`Lenovo`／`Acer`）合并后重复；已在 `constraints.py` 按词表别名归一为规范名并补测试，复测输出 `brands=['Lenovo']`、`excluded_brands=['Acer']`。真实两轮对话：第一轮 `question`（`awaiting=market`，`constraint_source=model`，purpose 为英文 “Video editing and occasional gaming”，budget 7500，usage 命中 gaming 与 design and video editing）；第二轮 `run_created`（`JD_CN`／CNY、预算口径 item、内存 32、存储取合同默认 512、品牌 Lenovo、排除 Acer、成色取合同默认 new）。该 run 状态为 `blocked`，因为本机 live 数据源是 Shop（仅 `SHOP_US`），`JD_CN` 未配置，属于预期阻塞，不是错误。live Shop 详情不返回品牌字段，品牌条件在缺少品牌证据时为 unknown。

## 2026-12-26：F3 小红书授权研究 + F5 京东浏览器兜底

本轮仅离线测试，未启动真实浏览器、未连接真实小红书 MCP、未调用模型或商品接口。

| 检查 | 本轮实际结果 |
| --- | --- |
| `backend/.venv/bin/python -m pytest -q` | **1216 passed, 3 skipped**，29.72 秒（新增 `tests/test_jd_browser.py` 35 项；`tests/test_research.py` 已在上一轮） |
| `backend/.venv/bin/python -m ruff check src tests` | 通过 |
| `backend/.venv/bin/python -m ruff format --check src tests` | 83 files already formatted |
| `npm --prefix frontend run test` | **86 passed**，7 个文件，35.5 秒 |
| `npm --prefix frontend run build` | TypeScript + Vite 通过；约 1.08 MB 主 JS 分包提示仍在 |

覆盖：F3 授权请求（不先同意不连 MCP）、允许后执行、拒绝/阻塞不编造笔记、无匹配词 `needs_terms`、不跳京东登录；F5 配置门槛、地址白名单、搜索页 HTML 解析（SKU/标题/展示价、忽略划线价、无效行跳过）、低频间隔与缓存边界、验证码/风控页停止并退避且不重试、登录页打开专用窗口并保持授权未执行、允许后恢复、拒绝即撤销且不再请求、Demo 模式保持原有 queued run、聊天与 API consent-reply 两条入口。均为假驱动/假时钟离线测试，不证明真实平台页面结构、登录态或风控表现。
