# Dependency choices and official verification

Checked 2026-12-23. Direct versions are pinned in `backend/pyproject.toml` / `frontend/package.json`; full dependency graphs are locked by `uv.lock` / `package-lock.json`. No unbounded "install all latest versions" is used.

The later live Agent increment pinned the already-installed `openai==2.54.0` as a direct dependency to send strict JSON actions over its Responses stream; M1's ChatOpenAI final-ranking call is no longer used. LangGraph still owns the bounded loop, and httpx talks to the fixed official Shop JSON-RPC endpoint. Shop protocol basis and actual verification are in `live-integration.md`. The selection notes below are kept from the original M0/M1 background.

## Official references

| Component | Usage | Official entry checked this time |
| --- | --- | --- |
| Python / uv | Python 3.12, reproducible dependency environment | `https://docs.astral.sh/uv/concepts/projects/sync/` |
| FastAPI | HTTP, Pydantic request models, exceptions, stream responses | `https://fastapi.tiangolo.com/tutorial/` |
| Pydantic | `model_validate` / `model_dump`, Decimal, extra-field rejection | `https://docs.pydantic.dev/latest/concepts/models/` |
| SQLAlchemy 2 | DeclarativeBase, Mapped / mapped_column, conditional transactions | `https://docs.sqlalchemy.org/en/20/orm/quickstart.html` |
| Alembic | Explicit `upgrade head`, initial migration | `https://alembic.sqlalchemy.org/en/latest/tutorial.html` |
| LangGraph | StateGraph, checkpointer, thread_id | `https://docs.langchain.com/oss/python/langgraph/persistence` and `https://docs.langchain.com/oss/python/langgraph/add-memory` |
| LangChain OpenAI | ChatOpenAI, strict json_schema, disabled SDK retries | `https://docs.langchain.com/oss/python/integrations/chat/openai` |
| OpenAI | Strict structured outputs and error boundaries; no assumed support for arbitrary models | `https://developers.openai.com/api/docs/guides/structured-outputs` |
| HTTPX | AsyncClient, stream, MockTransport | `https://www.python-httpx.org/async/` |
| React | Components, state, effects | `https://react.dev/learn` |
| Vite | Build, Node compatibility, local dev | `https://vite.dev/guide/` |
| Ant Design | React forms, state, tables, and Drawer | `https://ant.design/docs/react/introduce` |

Official docs were actually read over HTTPS; eBay method contracts were additionally cross-checked against the official OpenAPI — see the data-source doc. Package versions and Python / Node engine requirements are confirmed against PyPI / npm official release metadata, then verified by local install, test, and build. npm pins the official registry via project `.npmrc` and does not hard-code the machine's default private mirror URL into the lock file.

## Pinned combination

- Python 3.12 environment; the local project install is 3.12.16, Node 24.14.0. Requires Python `>=3.12,<3.13` and Node `>=22.12.0`.
- FastAPI 0.168.4 / Pydantic 2.12.4 / pydantic-settings 2.14.2 / HTTPX 0.28.1 / Uvicorn 0.38.0.
- SQLAlchemy 2.0.44 / Alembic 1.17.2.
- LangChain 1.3.9 / langchain-openai 1.1.14 / LangGraph 1.2.14 / langgraph-checkpoint-sqlite 3.1.2 / aiosqlite 0.21.0.
- React 19.2.4 / Ant Design 6.3.0 / TypeScript 5.9.3 / Vite 7.3.8.
- pytest 9.0.3 / pytest-asyncio 1.3.0 / Ruff 0.14.6 / Vitest 4.1.12 / Playwright 1.58.2.

## Compatibility and security revisions

The initial checkpoint plugin 3.0.1 combined with an unconstrained aiosqlite 0.22.1 reported `Connection has no attribute is_alive` in a real test; pinning aiosqlite 0.21.0 closed the loop and passed. The failure was not recorded as a pass.

Then `uv audit` and `npm audit` found known vulnerabilities in the earlier candidate combination. Following audit guidance, LangChain / LangGraph / checkpoint / settings / FastAPI / pytest and Vite / Vitest were upgraded; vulnerability ignores were not used to turn the audit green. The upgraded LangGraph SDK also dropped the old orjson dependency, and an npm-compatible security fix pinned esbuild to 0.28.2. Both audits ended with no known vulnerabilities; commands and scope are in the testing report.

All self-written code only handles JSON / fixed domain models; no pickle fallback, arbitrary web scraping, remote graph server, LangChain filesystem tools, or external tracing is enabled. Dependencies still need ongoing updates; an audit is not a security guarantee.

M1 uses the full Ant Design component set, so the production build still emits a single-chunk-over-500-KB warning. This is a performance optimization item, not hidden by raising the threshold; this round prioritized local end-to-end and trustworthy output and does not claim first-load size optimization is done.
