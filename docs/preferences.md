# 显式跨会话偏好

本模块实现持久化的软偏好管理，不是从聊天推断用户画像。只有用户明确确认的 PUT 才能保存；读取不会保存，也不会把历史预算、用途、个人资料或一次性条件写入偏好。没有自由文本 `note` 字段。允许的值仅为 `lower_price`、`more_ram`、`more_storage`，最多三个、不可重复，保留提交顺序。

前端召回后必须由用户显式点击“应用到本次需求”，不能在工作流启动时自动覆盖输入。预算、市场、币种、成色、最低内存/存储等硬条件仍由当前需求控制；这些排序偏好不能放宽硬条件。保存偏好与应用偏好是两个独立动作，GET 不代表用户同意应用。

## HTTP 契约

服务器挂载 `create_preference_router(store)`，公开品类只有 `laptop`。

| 操作 | 路径与参数 | 结果 |
| --- | --- | --- |
| 查看 | `GET /api/v1/preferences/laptop` | 200，当前记录或初始空记录 |
| 完整替换 | `PUT /api/v1/preferences/laptop` | 200，替换全部偏好并递增版本 |
| 删除 | `DELETE /api/v1/preferences/laptop?expected_revision=N` | 200，清空内容并递增版本 |

PUT JSON 示例：

```json
{"expected_revision": 0, "confirmed": true, "preferences": ["more_ram", "lower_price"]}
```

必须显式传入布尔值 `confirmed: true`；缺失、`false`、字符串或数字均拒绝。PUT 的 `expected_revision` 是非负整数，不接受字符串、布尔值或小数；上限为 9007199254740990，使返回的新版本仍是 JavaScript 安全整数。`preferences` 为必填数组，空数组可以显式保存，但删除操作更能表达忘记偏好的意图。

初始 GET 返回：

```json
{"category": "laptop", "revision": 0, "preferences": [], "updated_at": null}
```

首次写入版本为 1；后续成功写入/删除版本严格递增。`updated_at` 是 UTC ISO 8601 时间。DELETE **没有 JSON 请求体**，其版本仅通过查询参数传入。GET/PUT 不接受查询参数；DELETE 仅接受一个 `expected_revision`，未知字段、重复参数、`owner_id`、`category`、`note`、预算字段等均返回 422。响应不包含 owner 或数据库信息。

- 409：`{"detail":{"code":"preference_revision_conflict"}}`。重新 GET，由用户确认后使用新版本重试；不能静默重放覆盖另一窗口的修改。
- 422：`{"detail":{"code":"invalid_preference_request"}}`。不会反射非法输入。
- 503：`{"detail":{"code":"preference_storage_unavailable"}}`。不会返回驱动错误、连接串或凭证。

## 存储与生命周期

`PreferenceStore(database_url=..., owner_id=...)` 由服务器创建并绑定 owner；请求不能选择 owner。默认 owner 为 `local-user`，默认使用项目 `.data/preferences.sqlite3`，与业务数据库、LangGraph checkpoint 分离。

```python
from worthpilot.preference_api import create_preference_router
from worthpilot.preferences import PreferenceStore

store = PreferenceStore(database_url="sqlite:////absolute/local/path/preferences.sqlite3")
app.include_router(create_preference_router(store))
```

父应用负责在 lifespan 启动阶段调用 `store.create_schema()`，退出时调用 `store.close()`。导入模块不建引擎、不建目录、不建表；构造 store 仅创建惰性引擎，不连接数据库。`create_schema()` 才创建 SQLite 父目录及独立 `preferences` 表，不修改现有业务表，也不启动任何数据库服务。Schema 初始化可重复调用；这里是独立新表的显式初始化，不是现有业务 Alembic 迁移。以后修改该表结构需要显式迁移，`create_schema()` 不承担升级旧列的职责。

可直接调用 `get(category="laptop")`、`save(preferences, expected_revision=N, confirmed=True, category="laptop")`、`delete(expected_revision=N, category="laptop")`。仓储的复合主键是 `(owner_id, category)`；每次读写均包含这两个条件，仓储测试覆盖其它内部 category，而公开 API 固定为 laptop。MySQL 主键使用大小写敏感排序规则，避免不同 owner 被默认不区分大小写的排序规则合并。

并发采用数据库条件写入，不依赖进程锁：初次写入 INSERT 受复合主键约束；后续 UPDATE 必须匹配当前 revision。并发同版本操作恰有一个成功，其余报冲突。版本从不归零；删除将持久化内容置为 `[]`，保留 owner、category、新版本与更新时间的 tombstone。即使此前没有记录，成功 DELETE 也创建版本 1 的空 tombstone，阻止旧 revision 0 的写入恢复已删除内容。重复 DELETE 必须使用新的版本。不存在旧偏好的历史记录表。

这里的删除是数据库当前记录的逻辑内容删除，不承诺物理擦除 SQLite 页面、MySQL 日志、磁盘快照或外部备份。不要把数据库文件或带凭证 URL 放入版本控制；如需备份，由运行环境管理备份生命周期和访问权限，恢复过时备份也可能恢复旧状态。

owner 隔离是仓储边界，不等于认证。本应用仍是 loopback 本地单用户应用；公网/多用户部署需要真实认证、授权、CSRF/来源保护和独立安全评审。本 router 依赖父应用现有的本地请求保护，不自行宣称多租户安全。

## 可选 MySQL

只有明确配置 `mysql+pymysql` URL 时才使用 MySQL，没有自动探测、回退或远程服务启动。默认 SQLite 不需要 MySQL 驱动。显式安装锁定的可选依赖：

```sh
uv sync --project backend --extra mysql
```

`backend/pyproject.toml` 的 `mysql` extra 固定 `pymysql==1.2.0`，`backend/uv.lock` 保存解析结果。URL 形式为 `mysql+pymysql://USER:PASSWORD@HOST:3306/DATABASE?charset=utf8mb4`；凭证应在本地安全配置中注入，特殊字符需 URL 编码，不应复制到日志或文档。数据库/账号由用户自行预先准备；本模块只在显式初始化时创建表。MySQL 表要求 InnoDB，账号需要目标 schema 的建表及读写权限。生产连接还需按部署要求配置 TLS、最小权限及备份策略。若服务器认证插件需要额外加密支持，请按 PyMySQL 官方安装说明单独评审安装，本 extra 不默认携带 RSA 依赖。

2026-12-23 核对的官方资料：

- SQLAlchemy MySQL/PyMySQL URL、InnoDB 与方言支持：`https://docs.sqlalchemy.org/en/20/dialects/mysql.html#module-sqlalchemy.dialects.mysql.pymysql`
- PyMySQL 安装/认证依赖：`https://pymysql.readthedocs.io/en/latest/user/installation.html`
- PyMySQL 固定版本发布元数据：`https://pypi.org/project/PyMySQL/1.2.0/`

MySQL 方言编译和惰性连接测试可以离线运行，不等于真实 MySQL 集成通过。此实现未访问或启动真实 MySQL，也未声称通过集成验收。

## 验证

离线测试覆盖：导入/构造惰性、重启持久化、owner/category 隔离、同版本并发首次写入/更新/删除、过期版本、tombstone 防 ABA、明确同意、SQL/HTML 注入字符串、额外字段、超长及重复偏好、HTTP 契约、错误脱敏与引擎释放。

```sh
cd backend
WP_RUN_MYSQL_PREFERENCES_TESTS=0 .venv/bin/pytest tests/test_preferences.py -q
.venv/bin/ruff check src/worthpilot/preferences.py src/worthpilot/preference_api.py tests/test_preferences.py
```

真实 MySQL 集成测试默认跳过，只有同时设置 `WP_RUN_MYSQL_PREFERENCES_TESTS=1` 与专用 `WP_TEST_MYSQL_PREFERENCES_URL` 才运行；数据库名称必须以 `_test` 结尾。不要使用业务库 DSN。测试只创建/清理唯一随机测试 owner 的记录，不删除表或其它 owner 的数据。没有专用测试 DSN 时应保持跳过，不能把 SQLite 测试结果写成 MySQL 验收通过。
