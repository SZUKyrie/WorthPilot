# Local configuration, backup, and recovery

## Configuration

The backend reads `.env` from the project root and environment variables; environment variables win. The frontend reads no credentials. Without `.env` it is demo / scripted; the local `.env` has selected live/live + Shop, keeping the historical acceptance config, so re-submitting makes live calls. The default engine is now DAG, but historical live receipts only cover the old engine. Current differences are in `architecture.md` and `testing.md`. All commands run from the project root and listen only on loopback by default.

| Variable | Default | Meaning |
| --- | --- | --- |
| `WP_DATA_MODE` | demo | demo / live, independent of model mode |
| `WP_MODEL_MODE` | scripted | scripted / live |
| `WP_DATA_DIR` | project `.data` | relative paths resolve from the project root |
| `WP_DEMO_SCENARIO` | normal | normal / source_failure / partial / stale / empty, demo only |
| `WP_MODEL_PROVIDER` | openai | openai / wanqing; both use Responses, not guessing protocol from credential var names |
| `WP_CODEX_CONFIG` | unset | explicitly point to a Codex TOML; only reads the selected provider's connection metadata |
| `WP_MODEL_BASE_URL` | OpenAI v1 endpoint | used when no Codex config is given; HTTPS only, no embedded auth |
| `WP_MODEL_API_KEY_ENV` | OPENAI_API_KEY | credential env var name when no Codex config is given |
| `WP_LIVE_SOURCE` | ebay | ebay / shop / jd / bestbuy / pdd / taobao; local config is shop |
| `BESTBUY_API_KEY` / `WP_BESTBUY_ACCESS_APPROVED` / `WP_BESTBUY_STORAGE_APPROVED` / `WP_ALLOW_BESTBUY_CALLS` | empty / false | Best Buy Products API (US / USD) credentials and operator confirmations; blocked when unconfirmed |
| `PDD_CLIENT_ID` / `PDD_CLIENT_SECRET` / `WP_PDD_ACCESS_APPROVED` / `WP_PDD_STORAGE_APPROVED` / `WP_ALLOW_PDD_CALLS` | empty / false | Pinduoduo Duoduo Jinbao DDK (CN / CNY, experimental) credentials and operator confirmations |
| `TAOBAO_APP_KEY` / `TAOBAO_APP_SECRET` / `TAOBAO_ADZONE_ID` / `WP_TAOBAO_ACCESS_APPROVED` / `WP_TAOBAO_STORAGE_APPROVED` / `WP_ALLOW_TAOBAO_CALLS` | empty / false | Taobao Union (CN / CNY, experimental) credentials, adzone, and operator confirmations |
| `WP_ALLOW_SHOP_CALLS` | false | explicitly allow anonymous read-only Shop catalog; local config is true |
| `WP_MODEL_NAME` | empty | user-specified model that supports strict structured output; unverified models are not pre-filled |
| `OPENAI_API_KEY` | empty | backend secret only; never written to evidence, logs, or model context |
| `WP_ALLOW_MODEL_CALLS` | false | explicitly allow potentially billable network calls |
| `EBAY_ACCESS_TOKEN` | empty | app token for the chosen environment (explicit static token takes priority) |
| `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` | empty | optional: when no static token is set, swap an app token via client_credentials; memory only, never logged, in evidence, or in the database |
| `WP_EBAY_ENVIRONMENT` | production | production / sandbox; sandbox is not live product data |
| `WP_EBAY_ACCESS_APPROVED` | false | operator confirmed appropriate access permission |
| `WP_EBAY_STORAGE_APPROVED` | false | operator confirmed permission to store minimal facts and checkpoint copies |
| `WP_ALLOW_EBAY_CALLS` | false | explicitly allow authorized source network calls |
| `WP_MAX_TOOL_CALLS` | 12 | can be lowered, not raised above 12; retries count too |
| `WP_MAX_MODEL_CALLS` | 4 | 1–6 per run; raising the cap needs new authorization and is not a project-wide limit; DAG outputs at most 3072 tokens per call, old engine 1024 |
| `WP_AGENT_ENGINE` | dag | new DAG engine; action_loop kept for historical regression, fixed at submission |
| `WP_MAX_REVIEWS` / `WP_MAX_REPLANS` | 3 / 2 | independent caps, still bound by the shared call budget |
| `WP_MAX_CONCURRENCY` | 3 | same-layer tool concurrency cap, can be lowered |
| `WP_ALLOW_LIVE_CACHE` | false | enable only after confirming the source's actual permission; does not replace platform permission |
| `WP_MEMORY_DATABASE_URL` | empty | separate preferences.sqlite3; optional mysql+pymysql DSN, local setting only, see preferences.md |
| `WP_MODEL_TIMEOUT_SECONDS` | 45 | model request cap, can be lowered |
| `WP_TOOL_TIMEOUT_SECONDS` | 15 | can be lowered, not raised |
| `WP_RUN_TIMEOUT_SECONDS` | 120 | total active execution time limit, can be lowered, not raised |
| `WP_REQUIRE_AUTH` | false | when true all business requests must carry a valid Bearer token; keep API and worker consistent |
| `WP_WATCH_INTERVAL_SECONDS` | 60 | worker interval for checking price-watch tasks (1–3600 s) |
| `WP_API_PROXY` | `http://127.0.0.1:8000` | Vite-process-only API address, not a tool outbound URL |

After changing config, restart both API and worker. They must use the same `.env`, database, and modes; the worker refuses tasks with mismatched modes. Before shutting down or revoking credentials, stop the worker first, then edit config safely locally. The UI mode label only shows this task's execution config; it does not mean the current account has platform approval.

## Migration and worker

```bash
backend/.venv/bin/python -m worthpilot.worker --migrate
backend/.venv/bin/python -m worthpilot.worker --once
```

Migrations are run explicitly only by the user / setup; the API and resident worker do not race to auto-migrate. `--once` claims at most one task, useful for troubleshooting. The worker uses a macOS / Linux `fcntl` file lock and does not currently support a native Windows worker; Windows can be used after separate verification in a Linux environment. Do not delete the lock file while the worker is running, or the file-lock semantics break.

Events show queued / running, step, tool_attempt, tool_error, evidence_saved, reclaimed, and terminal states. Error content is a safe summary; raw provider exceptions are not written to the frontend. On worker restart, after acquiring the exclusive lock it immediately re-queues leftover running tasks (event `reclaimed`) and resumes from checkpoint when claimed; the same task auto-resumes at most 3 times, after which it is marked `failed` with error code `worker_interrupted` and requires an explicit new revision.

## Backup

Stop the API and worker first and confirm no writing processes, then save the entire data directory including the business/checkpoints SQLite, WAL, and SHM files, not just the main `.sqlite3` file:

```bash
mkdir -p .tools/backups
cp -R .data ".tools/backups/data-$(date +%Y%m%d-%H%M%S)"
```

Backups may contain user requirements and authorization facts; store per source retention policy; do not commit or upload. Do not mix `.env` credentials into business backups. If there is no permitted live-data authorization for backup, live should still be blocked.

## Recovery

Stop all project services, rename and keep the existing data directory, copy the user's explicitly chosen backup to `.data`, run a migration check, then start API and worker. Do not directly merge two SQLite files or blindly roll back across versions.

Recovery restores historical data and the claimable state of queued tasks. `checkpoints.sqlite3` stores LangGraph execution checkpoints used for resume after interruption; business state always comes from the database. running tasks in a backup are re-queued by the worker when claimed after recovery and resume from checkpoint, so checkpoint files must be backed up with the business database.

## Cleanup

Prefer the page's "Delete research" (in the research history card), which deletes the matching request, task, evidence, report, events, and checkpoints. External read-only requests already sent cannot be withdrawn, but late results cannot rebuild a business session. In extreme cases, clearing concurrent with a hard worker crash may leave invisible checkpoints; M1 does not implement auto-compaction/orphan scanning.

Full reset: stop all services, rename and archive the whole `.data`, then run migration to create an empty database; after confirming it is not needed, the user deletes the archive and backups. Do not batch-clean outside this project; no dangerous wildcard delete commands are provided. `.data/e2e` is separate browser test data, `.tools` is project-local tools/browser/cache, and both can be archived or manually cleaned after services and tests stop.

The initial bootstrap installer once created a symlink `~/.local/bin/python3.12` → project `.tools/python/.../bin/python3.12`; an attempt to clean it up was blocked by an environment safety hook and was not bypassed. Later `setup.sh` pinned `UV_PYTHON_BIN_DIR` to project `.tools/bin`. That external link is not an app dependency; if the user agrees, they can verify the target and delete the link themselves (do not delete the target Python environment).
