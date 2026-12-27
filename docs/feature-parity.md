# Ponder 五项能力对照

核对日期：2026-12-23。这里的 Ponder 指用户提供的五项参考要求，不表示已核查外部项目的源码、生产效果或指标。以当前实现为准，`DEVELOPMENT_PROMPT.md` 保留为原始目标。

代码与离线测试已完成；新版 DAG 已真实实测一轮，但仅部分链路验证，严格验收未全通过。依据为 `.data/dag-live-acceptance/receipt.json`，详细记录见 `docs/testing.md`，汇总见 `README.md`。历史 `action_loop` 的真实模型 + Shop 回执不能冒充新版 DAG 验收。

## 本轮真实验收如何解读

Wanqing 实际 2 次模型请求、Shop 8 次工具尝试，共 7687 tokens。模型生成 8 节点 Ref 计划（`origin=model`）；详情 3 成功、3 失败（2 个 `parse_error`、1 个 `unavailable`），比较节点为 `dependency_failed`。保留 3 条真实证据，确定性比较均为 `unknown`，模型 Reviewer 明确 `stop`，没有推荐。

业务运行状态为 `partial`；最终规则校验 `valid`，但审核方法为 `rules_fallback`、原因为 `model_not_requested`，不是 LLM 审核成功。严格 8 项检查中 7 项通过，`answer_audit` 未通过，因此回执 `status=failed`。这是已实测的部分链路，不是完整三阶段验收成功，也没有验证真实源重规划/缓存收益。

正式验收后未盲目完整重跑，也不为满足验收项破坏 stop 后不再调用 LLM 的边界。后续测试隔离失误另触发 1 次模型尝试，已中断并修复，总尝试 3 次未超过批准的 4 次；剩余授权已保守封存。事故不记为成功验收，核账见 `docs/testing.md`。

## 1. 动态 DAG、Ref 与受控执行

- `backend/src/worthpilot/dag_agent.py`：live Planner 输出结构化计划；`dag.py` 校验工具只读白名单、参数、唯一 ID、依赖、环与 Ref，解析后再次完整校验参数。
- Ref 只能读取声明的祖先成功结果中的 JSON 字段/列表元素，不执行表达式、不读取任意对象。分层并发最多 3；上游失败阻断依赖步骤，独立分支仍保留结果。
- 非法或不完整模型计划可显式降级到安全模板，记录 `origin=template` 和警告；scripted 本来就使用模板，不宣传为模型规划。其他模型/权限错误不能任意吞掉，也不暗中切换数据模式。
- 购物计划受限为一次搜索、详情及最终比较；不是通用代码执行器。测试入口：`backend/tests/test_dag.py`、`backend/tests/test_dag_pipeline.py`。

## 2. Reviewer 与局部重规划

- Reviewer 可返回 `finish/replan/clarify/stop`；程序再检查推荐资格、证据引用与预算，不能放宽硬条件。
- `StepResult` 持久化到 `execution_records`。复用只接受成功、只读、允许缓存、未过期且作用域/计划/参数/版本/依赖指纹一致的结果；所有直接依赖必须在本轮也被复用，规则递归成立。
- 上游重新执行，即便返回相同输出，下游也重新执行；独立未受影响分支可复用。比较节点总是重算，搜索/详情证据复用不刷新采集时间。
- 步骤缓存限同 owner、同 session 的轮次或 revision；跨会话的是偏好，不是商品结果。live 缓存默认关闭，并仍受来源保存权限约束。
- 测试入口：`backend/tests/test_dag_pipeline.py`、`backend/tests/test_dag_security_integration.py`。

## 3. 有界循环与授权等待

| 预算维度 | 用户参考 | 当前配置默认值 |
| --- | --- | --- |
| Reviewer 轮数 | 3 | 3 |
| 重规划次数 | 2 | 2 |
| 外部工具尝试 | 8 | 12 |

`config.py` 与 `pipeline.py` 采用 12 次工具尝试，而非声称精确复刻参考的 8 次。模板是 1 次搜索 + 至多 6 次详情，余量可用于受限读取重试/补查；重试也计入共享预算。另有默认 4 次模型请求、3 并发、15 秒单工具和 120 秒活动总时限。上限相互约束，不保证每次都能用满 2 次重规划。

额度由 `persistence.py` 在事务内先预留。无进展、重复失败、预算耗尽或取消时停止；终止决定后不追加模型回答审核。授权失效或需澄清可进入等待状态，但处理后需显式提交新 revision / 新 run，预算独立；尚未实现同一 run 原地恢复。

## 4. EvidenceStore 与回答核验

- `domain.py`、`pipeline.py`、`evidence_store.py` 保留报价来源、实体/变体、币种、金额口径、链接、采集/过期时间、工具与字段引用。未知费用不是零，硬条件使用 `passed/failed/unknown`。
- EvidenceStore 是当前 run 的受限证据视图，不是另一个数据库；模型只看有裁剪元数据的投影，不接收无界原文。金额、ID、链接等事实不截断，放不下则整条省略并标记。
- `audit_answer` 在模型审核前后都运行确定性校验。允许的模型不可用/超时/预算等情况产生 `rules_fallback`，不冒称 LLM 通过；模型明确否定或证据不匹配会拒绝发布。
- 小红书 XHS 仅提供不可信主观体验线索，不进入报价/规格硬条件事实，也不能修改工具权限。测试入口：`backend/tests/test_evidence_store.py`、`backend/tests/test_experiences.py`。
- 2026-12-26 起：F3 本地小红书 MCP 研究（先授权、已登录才查、不绕过登录/验证码/风控）与 F5 京东浏览器兜底（专用浏览器 profile + 京东登录态 + 用户明确授权、只读搜索页展示价、不是官方 API、拒绝即停止且不使用其他自动入口）已实现基础版本，仅离线测试通过，未做真实联网验证。详见 `docs/xiaohongshu-integration.md`、`docs/jd-integration.md`。

## 5. CommerceAdapter 与跨会话偏好

- `adapters.py` 的 `CommerceAdapter` 统一搜索、详情、恢复合法候选范围、能力与健康接口；存在 Demo、Shop、eBay、JD 实现。实现接口不等于取得平台授权或真实验收。
- `preferences.py` 按服务端 owner + category 持久化；公开 API 仅 `laptop`。只保存显式确认的 `lower_price/more_ram/more_storage`，不保存预算、个人资料或聊天推断。
- `PreferencesPanel.tsx` 分离查看、确认保存、显式应用和删除；应用只改软偏好，不能覆盖硬条件。revision 条件写及删除墓碑防止旧请求恢复内容。
- 参考方案使用 MySQL；本项目默认独立 SQLite，可选 MySQL，真实 MySQL 未联调，离线方言测试不等同于实例验收。详见 `docs/preferences.md`。

## 不应宣称的能力

- 购物对话可抽取并累积硬条件（预算、用途、内存／存储下限、成色、品牌偏好与排除项）：模型模式下由模型抽取并经字段校验，scripted 模式用规则保底，模型失败回退规则；品牌条件参与比较，缺失品牌证据记为 unknown。结构化表单仍是可编辑入口，表单不携带对话抽取的品牌字段。
- 本地单用户且 owner 由服务端绑定；不是已上线的多用户认证系统。
- 检查点、revision 和取消保护不等于同一 run 授权续跑；worker 崩溃恢复已实现（重新排队、检查点续跑、最多 3 次，超限标记失败），但不等于完整 M3 故障矩阵。
- eBay、JD、XHS 各有权限/配置阻塞；Shop 真实购物源仅 US/USD（`SHOP_US`），不做跨币种混排、汇率换算或跨市场到手价承诺。
- 离线 fixture 的 7→0 工具尝试仅证明该用例复用行为，不是线上降本、QPS、准确率或用户规模数据。
