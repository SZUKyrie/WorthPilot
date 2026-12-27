# 架构与契约

## 当前架构

默认 `WP_AGENT_ENGINE=dag`。API → 持久化 run → 独立 worker → LangGraph plan/execute/review/publish。Planner 生成受校验工具 DAG，执行器做有限并发、Ref 和作用域复用，Reviewer 做局部重规划，EvidenceStore 和模型/确定性核验控制发布。业务库新增 `execution_records`；偏好独立存储，默认 SQLite、可选 MySQL。工作台读取实际持久化执行记录，不显示伪造的固定图。

当前实现详见 `dag-executor.md`、`evidence-store.md`、`preferences.md`，综合导读见 `core-walkthrough.md`、能力差距见 `feature-parity.md`。新版 DAG 已做真实模型与 Shop 验收，但来源失败和证据不足导致模型停止，严格验收未全通过；完整回执、调用核账与测试隔离事故见 `testing.md`。

## 历史 M0/M1 架构快照

以下固定流程、旧模型封装和“尚未实现 M2”等描述仅保留作演进记录，不代表默认新引擎。历史真实动作循环见 `decisions/0002-live-agent.md`，本次状态以当前架构节及已列出的技术文档为准。

## 进程与数据流

```text
React + Ant Design (127.0.0.1:5173)
       │ REST / 持久化 SSE；Vite 同源代理
       ▼
FastAPI (127.0.0.1:8000)
       │ 事务提交：需求 revision + run + 初始事件
       ▼
SQLite business.sqlite3 ◄──── 独立单 worker + OS 文件锁
 sessions / requests / runs      │ 原子领取、预算计数、状态再检查
 evidence / events              ▼
       ▲                 LangGraph 固定流程
       │            search → details → compare → report
       │                        │             │
       │                   先写证据      可选实际模型排序
       └────────────────────────┘             │
                          确定性报告核验 ◄─────┘
                       （模型只返回候选 ID）

LangGraph → checkpoints.sqlite3：外层流程的持久化状态
```

模块化单体，不拆微服务。API 不使用请求内 background task 执行长任务。浏览器断开不影响 worker。API 同步数据库操作由 FastAPI 在线程池处理，SSE 与 worker 中的数据库操作使用 `asyncio.to_thread`；外部 HTTP 为异步、超时受限。M1 工具顺序执行，并发度 1，M2 再实现受控 DAG 并发。

## 框架与自研边界

- LangChain `ChatOpenAI.with_structured_output` 负责模型接入；不自写 SDK。OpenAI 模型名由服务端配置，严格 JSON Schema，不启用工具调用和自动重试。
- LangGraph `StateGraph` / SQLite checkpointer 保存固定流程执行状态；worker 重启后据此续跑中断的任务。检查点不是业务数据库，也不是事件日志，业务状态始终以数据库为准。
- 自研：结构化需求、版本／幂等键、任务执行权、证据权限边界、Decimal 费用、三态检查、工具预算、稳定比较与报告发布。
- LangSmith 网络追踪在执行上下文中显式关闭；业务事实不默认上传追踪平台。模型上下文仅含当前合格候选的有限字段和证据 ID，不含卖家描述、完整历史、token 或原始响应。

## 领域契约

`ShoppingRequest` 是请求内容；`RequestRecord` 与 `Run` 包装服务端的 `owner_id`、`session_id` 和 `revision`。M1 只有 `laptop`、明确选择 `EBAY_US / USD`。缺市场、币种、预算或预算口径时保存为 `waiting_for_input`，不会调用工具。

M1 快照：最初不实现自然语言硬条件抽取，用途只是背景信息，内存、存储、成色与预算以可编辑表单为准。后续已加入购物对话硬条件抽取：规则层从自然语言解析预算、用途、内存／存储下限、成色、品牌偏好与排除项；模型模式（live）下由模型按严格 Schema 抽取并逐字段校验后叠加，scripted 模式或模型失败时回退规则。品牌约束进入 `ShoppingRequest`（`brands` / `excluded_brands`）并参与 `verification.compare`；无品牌证据时记为 unknown。补充澄清通过新 revision / 新 run 重新提交，原等待任务取消，不冒充 LangGraph interrupt/resume。

`ProductCandidate` 保存具体配置，`Offer` 分离来源、商品／变体身份、报价市场／币种、Decimal 标价和费用。未知属性为 null；仅标价预算不隐含税费或运费已知；按总费用比较时任一费用未知会得到 unknown，已知小计超预算仍可 failed。一般型号或标题不被猜测为变体规格。

`Evidence` 绑定 owner / run / mode / market / 工具执行 ID，保存实际读取时间、有效期、事实快照和字段引用。合成目录的编写日期不冒充采集时间。报价 TTL 为本地保守的 15 分钟展示有效期，不是平台成交保证，也不是跨运行缓存政策。

`ComparisonResult` 的每项硬条件附证据 ID。failed 优先于 unknown；只有全部 passed 才进入主要候选组。无依据价格、链接、规格、错误推荐 ID、跨 owner/run/mode 引用均在发布前拒绝。

`DecisionReport` 绑定需求版本与模式；最多 3 个主要候选，其余保留在表格。scripted 按显式软偏好顺序，继而按同口径金额升序，最后按候选 ID 稳定排序，不生成假精确分数。live 模型只能对通过候选返回 ID 排序，模型失败则保留程序比较、报告明确部分结果且不发布模型推荐。事实文案始终由程序生成。

## 状态、预算与持久化

```text
提交 → waiting_for_input | blocked | queued
queued → running | cancelled
running → succeeded | partial | failed | blocked | cancelled
waiting_for_input → cancelled（M1 补充条件创建新版本）
终态不可由迟到 worker 回写为 running / succeeded
```

每次新 revision 是新的预算，关联同一 session。`Idempotency-Key` 在会话内唯一；同键同请求返回同 run，同键不同内容返回 409；expected_revision 过期返回 409。新版本在同一事务取消旧非终态任务。历史报告仍可读取，但不会成为新版本报告。

worker 用文件锁限制一个实例。领取和工具／模型调用计数使用 SQLite 事务与条件更新；随机 claim_token 表示执行权。失败尝试也消耗额度。默认至多 12 次工具尝试、1 次实际模型调用，模型输出预算 512 tokens；每工具至多重试 1 次、15 秒超时、活动总时限 120 秒。只对临时只读错误有限重试；Retry-After 大于 2 秒则停止本轮重试，而不是提前调用。SDK 隐式重试禁用。

用户取消后不发起新调用，已发出的只读请求尽力等待自身超时，结果不再发布。M1 不承诺在途网络立即终止。worker 重启时在取得独占文件锁后立即把遗留的 running 任务重新排队，领取后从检查点继续：已完成的步骤不重跑，不重置预算；同一任务最多自动续跑 3 次，仍反复中断则标记 `failed`（`worker_interrupted`）。

报告与证据保存前检查执行权、当前 revision 和会话存在性。清除会话级联删除业务数据并删除对应检查点；正在执行的任务最终再检查删除状态并清理迟到检查点。崩溃残留文件仍需离线维护，见运维说明。

## 资源 API

| 路径 | 用途 |
| --- | --- |
| `GET /api/v1/health` | API / 数据库可读，明确不探测 worker |
| `GET /api/v1/capabilities` | 模式、配置阻塞、范围，不暴露凭证、不联网冒充健康探测 |
| `POST/GET /api/v1/sessions` | 创建／列出本地会话 |
| `GET/DELETE /api/v1/sessions/{id}` | 查询历史／清除 |
| `POST /api/v1/sessions/{id}/runs` | 提交新需求并持久化运行；携带 expected_revision 和 Idempotency-Key |
| `GET /api/v1/runs/{id}` | 状态、计数、错误、报告 |
| `POST /api/v1/runs/{id}/cancel` | 幂等取消非终态任务 |
| `GET /api/v1/runs/{id}/plan` | 固定 M1 步骤列表 |
| `GET /api/v1/runs/{id}/evidence` | 当前运行证据 |
| `GET /api/v1/runs/{id}/report` | 报告；未生成时 409 |
| `GET /api/v1/runs/{id}/events?after=N` | 持久化递增事件，每页最多 200 条 |
| `GET /api/v1/runs/{id}/stream?after=N` | SSE，兼容 Last-Event-ID，先持久化再发出 |

M1 没有旧等待点的恢复接口，不用相同名字包装完整重跑。前端 SSE 失败显示重连状态，同时用只读轮询兜底；事件按数据库事实展示，不请求隐藏思维链。

## 安全边界

只有本地单用户身份 `local-user`，从服务端确定。仓储层按 owner 过滤并通过第二身份测试，但没有完整登录认证，禁止公网或多用户使用。默认回环监听，限制 Host / Origin 和请求体；模型不能声明工具、出站 URL、代码或增加预算。

出站只有固定 eBay 环境地址和 OpenAI 地址，不跟随 HTTP 重定向。eBay 搜索单页最多 6 条，响应限制 1 MB、嵌套深度 20、有限字符串；详情 ID 必须来自本次搜索。商品链接严格白名单与 HTTPS，移除追踪查询；demo 没有伪造链接。前端使用 React 转义，不渲染来源 HTML。
