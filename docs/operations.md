# 本地配置、备份与恢复

## 配置

后端从项目根目录 `.env` 和环境变量读取；环境变量优先。前端不读取任何凭证。没有 `.env` 时就是 demo / scripted；本机 `.env` 已选 live/live + Shop，保留历史验收配置，重新提交会产生真实调用。默认引擎已升级 DAG，但历史真实回执仅覆盖旧引擎。当前差异见 `architecture.md`、`testing.md`。所有命令从项目根目录执行，默认只监听回环地址。

| 变量 | 默认值 | 含义 |
| --- | --- | --- |
| `WP_DATA_MODE` | demo | demo / live，和模型模式独立 |
| `WP_MODEL_MODE` | scripted | scripted / live |
| `WP_DATA_DIR` | 项目 `.data` | 相对路径按项目根目录解析 |
| `WP_DEMO_SCENARIO` | normal | normal / source_failure / partial / stale / empty，仅 demo 生效 |
| `WP_MODEL_PROVIDER` | openai | openai / wanqing；都使用 Responses，不是按凭证变量名猜协议 |
| `WP_CODEX_CONFIG` | 未设置 | 显式指定 Codex TOML；仅读取被选 provider 的连接元数据 |
| `WP_MODEL_BASE_URL` | OpenAI v1 端点 | 不指定 Codex 配置时使用；仅 HTTPS，禁止内嵌认证信息 |
| `WP_MODEL_API_KEY_ENV` | OPENAI_API_KEY | 不指定 Codex 配置时的凭证环境变量名 |
| `WP_LIVE_SOURCE` | ebay | ebay / shop / jd / bestbuy / pdd / taobao；本机配置为 shop |
| `BESTBUY_API_KEY` / `WP_BESTBUY_ACCESS_APPROVED` / `WP_BESTBUY_STORAGE_APPROVED` / `WP_ALLOW_BESTBUY_CALLS` | 空 / false | Best Buy Products API（US / USD）凭证与操作者确认；未确认时阻断 |
| `PDD_CLIENT_ID` / `PDD_CLIENT_SECRET` / `WP_PDD_ACCESS_APPROVED` / `WP_PDD_STORAGE_APPROVED` / `WP_ALLOW_PDD_CALLS` | 空 / false | 拼多多多多进宝 DDK（CN / CNY，实验性）凭证与操作者确认 |
| `TAOBAO_APP_KEY` / `TAOBAO_APP_SECRET` / `TAOBAO_ADZONE_ID` / `WP_TAOBAO_ACCESS_APPROVED` / `WP_TAOBAO_STORAGE_APPROVED` / `WP_ALLOW_TAOBAO_CALLS` | 空 / false | 淘宝联盟（CN / CNY，实验性）凭证、adzone 与操作者确认 |
| `WP_ALLOW_SHOP_CALLS` | false | 显式允许匿名只读 Shop 目录；本机配置为 true |
| `WP_MODEL_NAME` | 空 | 用户明确指定支持严格结构化输出的模型，不预填未经验证型号 |
| `OPENAI_API_KEY` | 空 | 仅后端 secret；不写入证据、日志或模型上下文 |
| `WP_ALLOW_MODEL_CALLS` | false | 显式允许可能收费的网络调用 |
| `EBAY_ACCESS_TOKEN` | 空 | 指定环境的应用 token（静态指定优先） |
| `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` | 空 | 可选：未指定静态 token 时用 client_credentials 自动换取应用 token；仅内存保存，不写入日志、证据或数据库 |
| `WP_EBAY_ENVIRONMENT` | production | production / sandbox；沙箱不是实时商品数据 |
| `WP_EBAY_ACCESS_APPROVED` | false | 操作者已确认适当的访问许可 |
| `WP_EBAY_STORAGE_APPROVED` | false | 操作者已确认保存最小事实与检查点副本的权限 |
| `WP_ALLOW_EBAY_CALLS` | false | 显式允许授权来源网络调用 |
| `WP_MAX_TOOL_CALLS` | 12 | 可降低，不可超过 12；重试同样计数 |
| `WP_MAX_MODEL_CALLS` | 4 | 每次运行 1–6 次；提高上限需新授权，不是项目累计限额；DAG 每次输出最多 3072 tokens，旧引擎 1024 |
| `WP_AGENT_ENGINE` | dag | 新 DAG 引擎；action_loop 保留历史回归，提交时固化 |
| `WP_MAX_REVIEWS` / `WP_MAX_REPLANS` | 3 / 2 | 独立上限，仍受共享调用预算限制 |
| `WP_MAX_CONCURRENCY` | 3 | 同层工具并发上限，可降低 |
| `WP_ALLOW_LIVE_CACHE` | false | 来源实际许可确认后才可启用，不代替平台权限 |
| `WP_MEMORY_DATABASE_URL` | 空 | 独立 preferences.sqlite3；可选 mysql+pymysql DSN，仅本机设置，见 preferences.md |
| `WP_MODEL_TIMEOUT_SECONDS` | 45 | 模型请求上限，可降低 |
| `WP_TOOL_TIMEOUT_SECONDS` | 15 | 可降低，不可提高 |
| `WP_RUN_TIMEOUT_SECONDS` | 120 | 活动执行总时限，可降低不可提高 |
| `WP_REQUIRE_AUTH` | false | true 时所有业务请求必须带有效 Bearer token；API 与 worker 保持一致 |
| `WP_WATCH_INTERVAL_SECONDS` | 60 | worker 检查价格观察任务的间隔（1–3600 秒） |
| `WP_API_PROXY` | `http://127.0.0.1:8000` | Vite 进程专用 API 地址，不是工具出站 URL |

修改配置后同时重启 API 与 worker。两者必须使用相同 `.env`、数据库和模式；worker 拒绝执行模式不一致的任务。关闭或撤销凭证前先停止 worker，再在本地安全编辑配置。UI 模式标签仅表明本任务的执行配置，不表示当前账号已获得平台批准。

## 迁移与 worker

```bash
backend/.venv/bin/python -m worthpilot.worker --migrate
backend/.venv/bin/python -m worthpilot.worker --once
```

迁移只由用户／setup 显式执行，API 和常驻 worker 不争抢自动迁移。`--once` 领取最多一个任务，适合排障。worker 使用 macOS / Linux `fcntl` 文件锁，当前不支持原生 Windows worker；Windows 可在 Linux 环境另行验证后使用。不要在 worker 运行时删除锁文件，否则文件锁语义会失效。

事件中可观察 queued / running、step、tool_attempt、tool_error、evidence_saved、reclaimed 和终态。错误内容是安全摘要，不把原始服务商异常写到前端。worker 重启时会在取得独占锁后立即把遗留的 running 任务重新排队（事件 `reclaimed`），领取后从检查点续跑；同一任务最多自动续跑 3 次，超过后标记 `failed` 且错误码为 `worker_interrupted`，需要显式提交新版本。

## 备份

先停止 API 和 worker，确认没有写入进程，再保存整个数据目录，包含 business/checkpoints 的 SQLite、WAL 和 SHM 文件，不只复制主 `.sqlite3` 文件：

```bash
mkdir -p .tools/backups
cp -R .data ".tools/backups/data-$(date +%Y%m%d-%H%M%S)"
```

备份可能含用户需求和授权事实，按来源保留政策保存；不要提交或上传。不要把 `.env` 凭证混入业务备份。没有允许备份的真实数据授权时仍应阻断 live。

## 恢复

停止所有本项目服务，将现有数据目录改名保留，再复制用户明确选择的备份为 `.data`，执行迁移检查，启动 API 和 worker。不能直接合并两个 SQLite 文件或跨版本盲目回滚。

恢复历史数据与 queued 任务的可领取状态。`checkpoints.sqlite3` 保存 LangGraph 执行检查点，用于中断后续跑；业务状态始终以数据库为准。备份中的 running 任务在恢复后由 worker 领取时会先被重新排队并从检查点续跑，因此检查点文件应与业务数据库一起备份。

## 清理

优先用页面「清除本会话」，会删除对应需求、任务、证据、报告、事件和检查点。已经发出的外部只读请求无法撤销，但迟到结果不能重建业务会话。极端情况下清除与 worker 硬崩溃同时发生可能残留不可见检查点，M1 不实现自动压缩／孤儿扫描。

彻底重置：停止全部服务后，将整个 `.data` 改名归档，然后运行迁移生成空库；确认不需要后由用户自行删除归档与备份。不要在此项目以外批量清理，不提供危险通配删除命令。`.data/e2e` 是独立浏览器测试数据，`.tools` 是项目本地工具／浏览器／缓存，可在服务和测试停止后按需归档或手动清理。

初次引导安装器曾创建 `~/.local/bin/python3.12` → 项目 `.tools/python/.../bin/python3.12` 的符号链接，尝试清理时被环境安全 hook 阻止，未绕过。后续 `setup.sh` 已固定 `UV_PYTHON_BIN_DIR` 为项目 `.tools/bin`。该外部链接不是应用依赖；如用户同意可自行确认目标后删除链接（不要删除目标 Python 环境）。
