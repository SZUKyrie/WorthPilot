# 核心代码导读：双层图、证据与偏好

核对日期：2026-12-23。按当前默认 `WP_AGENT_ENGINE=dag` 讲解；旧 `action_loop` 保留兼容。实现与离线测试已有记录；新版已完成一轮真实实测，但仅部分链路验证、严格验收未全通过，依据为 `.data/dag-live-acceptance/receipt.json`，详细数字见 `docs/testing.md`。

## 1. 从一次请求看双层图

先读 `backend/src/worthpilot/api.py`、`persistence.py`、`worker.py` 和 `pipeline.py`。API 保存需求 revision 和 run；独立 worker 领取执行权，`execute_run` 检查模式、引擎及来源门槛后选择执行图。浏览器只读事件/结果，不承担任务调度。

```text
外层 LangGraph：plan → execute → review → publish
                 ↑                 │
                 └──── replan ─────┘

内层工具 DAG（模板示例，不代表所有模型计划）：
 search → detail_0 … detail_5 → compare
          独立详情同层、最多 3 并发
```

`dag_agent.py` 的 `DagShoppingAgent.graph` 负责外层轮次和决策；`dag.py` 的 `DagExecutor` 只执行一轮受校验计划，不调用模型、不自己重规划。SQLite checkpointer 保存外层状态，业务库保存需求、证据、预算和执行记录；有检查点不表示已实现自动恢复。

`plan` 在 live 模式调用结构化 Planner；scripted 使用模板。非法/不完整计划可退到明确标识的模板，不把降级叫作模型成功，也不将 live 数据偷偷替换为 fixture。

## 2. Ref 为什么不是任意工具调用

`PlanStep` 保存 `step_id/tool_name/arguments/depends_on/goal`。例如详情节点的参数：

```json
{"item_ids":{"$ref":{"step_id":"search","path":["slots",0]}}}
```

该节点还必须声明 `depends_on: ["search"]`。`search` 输出六个槽位，每槽为零或一个候选 ID；空槽不发详情请求。Ref 沿 JSON 字典/列表取值，不使用 eval、属性访问或字符串代码插值。

`validate_plan` 先检查唯一 ID、服务端只读工具白名单、依赖存在、无环以及 Ref 只能指向声明祖先。静态参数先校验，未解析 Ref 只做可行的部分 schema 检查；运行时解析成功后再完整 Pydantic 校验。自定义校验不能假称已在静态阶段全部完成。

执行器按拓扑层等待，每层受 semaphore 限制；上游失败不会被替换成空值继续执行，依赖节点记录失败，独立分支可完成。预算/取消等控制异常向外传播。购物层再限制一次搜索、至少一个详情与一个最终比较，并校验详情 ID 属于本次合法搜索范围。

## 3. 安全缓存是依赖闭包

阅读 `DagExecutor._reuse_reason` 和 `DagShoppingAgent.result`，复用需要同时满足：

1. 工具只读且允许复用，旧步骤成功，结果未过期。
2. owner、session、市场、币种、数据模式、来源和授权作用域相同；指纹不是认证或数字签名，持久化仓储仍需权限控制。
3. 原始步骤定义（包括 Ref 与目标）、解析后的标准化参数、工具版本、TTL 策略、输出及依赖指纹一致。
4. 每个直接依赖在本次执行中也复用了旧结果。此条件逐层传递，所以任一上游重新执行，即使输出相同，所有受影响后代仍重跑。

结果 TTL 不超过依赖最早到期时间，命中不会续期。当前购物工具默认 TTL 为 900 秒；live 缓存默认关闭，开启也不能越过来源保存许可。当前并没有完整的“价格/库存/静态规格多 TTL”产品策略。

`previous_execution` 从同 owner、同 session 的较早 DAG revision 取持久化记录；这是跨 revision 复用，不是跨会话共享商品缓存。预算、成色、预算口径等影响源查询的输入进入搜索/详情工具版本指纹；比较节点 `reusable=False`，当前完整需求参与其版本计算。

`before_step` 只检查运行仍有效，不预留工具费额；命中不执行工具包装器。`on_result` 在下一层前完成：复用搜索时恢复合法候选范围，复用详情时复制到新 run 并重建证据引用，保留原采集/到期时间。比较因此读取新 run 的证据，而非引用旧报告。

## 4. 预算和停止不是提示词承诺

`Repository.reserve` 在事务内校验运行状态、claim token 与当前 revision，再条件更新计数；并发分支共享同一账本。`Pipeline.tool` 每次实际尝试先预留，允许的短暂读取错误最多重试一次，重试同样计数。比较是本地计算，不计外部工具尝试。

`Settings` 默认 3 次复核、2 次重规划、12 次工具尝试（参考要求是 8）、4 次模型请求、3 并发、15 秒单工具与 120 秒活动总时限。Planner、Reviewer、回答审核共用模型预算；重规划还检查后续所需额度，因此这些是上限，不是保证执行轮数。

Reviewer 的建议必须通过程序检查；无进展、重复失败、预算耗尽会停止。live 终止决定后不再追加 LLM 审核，仍保留规则核验。授权失败/澄清可等待用户；补充后提交新 revision 和新 run，预算独立，尚不能同一 run 原地续跑。

`record_execution/save_evidence/finish` 等关键写入在事务中再检查有效执行权，防止取消或新 revision 后的迟到写入。已经到达平台的请求不保证撤回；worker 重启也不等于自动恢复旧任务。

## 5. 证据先于推荐

`Pipeline.details` 保存 `Evidence`，包括作用域、来源实体、事实快照、采集/到期时间、工具 ID 和字段引用。`verification.py` 用 Decimal 与明确价格口径比较，输出 `passed/failed/unknown`；未知费用不是零，标题不是规格证明，推荐只能来自全部硬条件通过的候选。

`evidence_store.py` 是已读取证据的作用域视图，不负责数据库或网络。普通观察默认最多 6 条、24,000 字符，回答审核最多 18 条且仍受字符预算约束；这是字符而非 token 预算。非关键文本可裁剪，金额、ID、链接等事实不能截断，容纳不下就整条省略并写明原因。

`audit_answer` 先规则校验，再可选 LLM 审核，最后再次规则校验，防止审核期间过期或报告改变。回执区分 `llm_and_rules` 与 `rules_fallback`；模型明确否定、引用不匹配不能靠回退洗成通过。允许的模型不可用、预算等情况才回退；取消和程序错误不伪装成审核成功。审核只约束结构化事实，不替任意自由文案或商家声称背书。

XHS 体验在独立主观区展示，标为不可信外部内容，不能变成价格、规格或硬条件通过依据；授权与真实联调状态也独立于商品源。

## 6. 长期偏好不是自动用户画像

`preferences.py` 按 `(owner_id, category)` 保存枚举软偏好；owner 来自服务端，公开品类仅 laptop。API 为 `GET/PUT/DELETE /api/v1/preferences/laptop`，PUT 必须有 `confirmed:true` 和 `expected_revision`；DELETE 用查询参数 `expected_revision`，无请求体。

更新用 revision 条件写，冲突返回 409；删除清空内容并递增版本，保留墓碑，防止旧版本回写恢复。删除不是磁盘/备份安全擦除。默认独立 SQLite，`WP_MEMORY_DATABASE_URL` 可显式选择 MySQL；后者未做真实实例联调，不迁移业务库或检查点。

`frontend/src/PreferencesPanel.tsx` 只在明确确认后保存，只有点击应用才修改本次软偏好；`App.tsx` 不因此改动预算、市场、币种等硬条件。冲突刷新已保存状态但不自动重试写入。跨会话持久化不意味着多用户登录已实现。

## 7. 如何核对而不夸大

- `frontend/src/ExecutionPanel.tsx` 从 `/api/v1/runs/{id}/execution` 展示真实持久化轮次、Ref、状态、复用原因及独立 audit 回执；历史空记录不补造计划。
- `backend/tests/test_dag_pipeline.py` 的 fixture 用例首次 7 次工具尝试，修改最低 RAM 后为 0；搜索/详情复用而比较重算。8 个模板节点不等于 8 次外部调用，7→0 也不等于模型费用下降或线上性能结论。
- 结合 `backend/tests/test_dag.py`、`test_dag_security_integration.py`、`test_evidence_store.py`、`test_preferences.py` 阅读离线断言，执行结果查 `docs/testing.md`；本次文档编写没有调用真实模型/API。
- 完整自然语言多轮、同一 run 恢复、多用户认证仍未交付；eBay/JD/XHS 受权限阻塞，真实 Shop 仅 US/USD。旧引擎真实回执不能证明新版 DAG 完整验收通过。

本轮真实模型生成 8 节点 Ref 计划（`origin=model`），部分详情失败使比较节点依赖失败；报告仍可对已落库的 3 条真实证据作确定性比较，结果均为 `unknown`。模型 Reviewer 返回 `stop`，不推荐，也不再请求 LLM 回答审核。规则回执虽为 `valid`，方法仍是 `rules_fallback/model_not_requested`；业务 run 为 `partial`，严格验收因 `answer_audit` 未通过而为 `failed`。三种状态分别描述业务结果、规则校验和验收覆盖，不能合并成“全通过”。
