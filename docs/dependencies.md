# 依赖选择与官方核对

核对日期 2026-12-23。直接版本固定在 `backend/pyproject.toml` / `frontend/package.json`，完整依赖图分别由 `uv.lock` / `package-lock.json` 锁定；不使用无上限的「安装所有最新版本」。

后续 live Agent 增量将已安装的 `openai==2.54.0` 显式固定为直接依赖，用其 Responses stream 发送严格 JSON 动作；不再使用 M1 的 ChatOpenAI 最终排序调用。LangGraph 仍负责有界循环，httpx 负责固定官方 Shop JSON-RPC 端点。Shop 官方协议依据和实际验证见 `live-integration.md`。下方选型描述保留原 M0/M1 背景。

## 官方资料

| 组件 | 使用范围 | 本次核对的官方入口 |
| --- | --- | --- |
| Python / uv | Python 3.12、可重复依赖环境 | `https://docs.astral.sh/uv/concepts/projects/sync/` |
| FastAPI | HTTP、Pydantic 请求模型、异常、流响应 | `https://fastapi.tiangolo.com/tutorial/` |
| Pydantic | `model_validate` / `model_dump`、Decimal、额外字段拒绝 | `https://docs.pydantic.dev/latest/concepts/models/` |
| SQLAlchemy 2 | DeclarativeBase、Mapped / mapped_column、条件事务 | `https://docs.sqlalchemy.org/en/20/orm/quickstart.html` |
| Alembic | 显式 `upgrade head`，初始迁移 | `https://alembic.sqlalchemy.org/en/latest/tutorial.html` |
| LangGraph | StateGraph、checkpointer、thread_id | `https://docs.langchain.com/oss/python/langgraph/persistence` 与 `https://docs.langchain.com/oss/python/langgraph/add-memory` |
| LangChain OpenAI | ChatOpenAI、strict json_schema、禁用 SDK 重试 | `https://docs.langchain.com/oss/python/integrations/chat/openai` |
| OpenAI | 严格结构化输出与错误边界；不预设任意模型支持 | `https://developers.openai.com/api/docs/guides/structured-outputs` |
| HTTPX | AsyncClient、stream、MockTransport | `https://www.python-httpx.org/async/` |
| React | 组件、状态与副作用 | `https://react.dev/learn` |
| Vite | 构建、Node 兼容要求、本地开发 | `https://vite.dev/guide/` |
| Ant Design | React 表单、状态、表格和 Drawer | `https://ant.design/docs/react/introduce` |

官方文档通过 HTTPS 实际读取；eBay 方法契约额外通过官方 OpenAPI 核对，见数据源文档。包版本和 Python / Node 引擎要求通过 PyPI / npm 官方发布元数据确认，再经本地安装、测试和构建验证。npm 使用项目 `.npmrc` 固定官方 registry，不把本机默认私有镜像 URL 固化进锁文件。

## 固定组合

- Python 3.12 环境；本机项目内安装为 3.12.16，Node 24.14.0。要求 Python `>=3.12,<3.13` 与 Node `>=22.12.0`。
- FastAPI 0.168.4 / Pydantic 2.12.4 / pydantic-settings 2.14.2 / HTTPX 0.28.1 / Uvicorn 0.38.0。
- SQLAlchemy 2.0.44 / Alembic 1.17.2。
- LangChain 1.3.9 / langchain-openai 1.1.14 / LangGraph 1.2.14 / langgraph-checkpoint-sqlite 3.1.2 / aiosqlite 0.21.0。
- React 19.2.4 / Ant Design 6.3.0 / TypeScript 5.9.3 / Vite 7.3.8。
- pytest 9.0.3 / pytest-asyncio 1.3.0 / Ruff 0.14.6 / Vitest 4.1.12 / Playwright 1.58.2。

## 兼容与安全修订

最初的检查点插件 3.0.1 搭配无约束解析出的 aiosqlite 0.22.1，在真实测试中报 `Connection has no attribute is_alive`；固定 aiosqlite 0.21.0 后闭环通过。没有把失败写成通过。

随后执行 `uv audit` 与 `npm audit` 发现旧候选组合中的已知漏洞。根据审计建议更新 LangChain / LangGraph / 检查点 / settings / FastAPI / pytest 和 Vite / Vitest；没有使用忽略漏洞 ID 的方式让审计变绿。升级的 LangGraph SDK 同时移除了旧 orjson 依赖，npm 兼容范围内的安全修复将 esbuild 锁至 0.28.2。最终两侧审计均为无已知漏洞，命令和范围见测试报告。

所有自编代码只处理 JSON / 固定领域模型，未开启 pickle 回退、任意网页抓取、远程 graph server、LangChain 文件系统工具或外部追踪。仍需持续更新依赖，审计不等于安全保证。

M1 使用 Ant Design 完整组件集合，生产构建仍会给出单 chunk 超过 500 KB 的体积提醒。这是性能优化项，不以调大阈值掩盖；本次先保证本地端到端和可信输出，不宣称已完成首屏体积优化。
