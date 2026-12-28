# Explicit cross-session preferences

This module implements persisted soft-preference management, not user profiling inferred from chat. Only a PUT explicitly confirmed by the user can save; reading never saves, and historical budgets, purposes, personal profiles, or one-off conditions are never written into preferences. There is no free-text `note` field. The only allowed values are `lower_price`, `more_ram`, `more_storage`, at most three, no duplicates, preserving submission order.

After the frontend recalls them, the user must explicitly click "Apply saved preferences"; input is never auto-overridden at workflow start. Hard constraints such as budget, market, currency, condition, and minimum RAM/storage are still controlled by the current request; these ordering preferences cannot loosen hard constraints. Saving preferences and applying preferences are two independent actions; GET does not mean the user consented to applying.

## HTTP contract

The server mounts `create_preference_router(store)`; the only public category is `laptop`.

| Action | Path and params | Result |
| --- | --- | --- |
| View | `GET /api/v1/preferences/laptop` | 200, current record or initial empty record |
| Full replace | `PUT /api/v1/preferences/laptop` | 200, replaces all preferences and bumps version |
| Delete | `DELETE /api/v1/preferences/laptop?expected_revision=N` | 200, clears content and bumps version |

PUT JSON example:

```json
{"expected_revision": 0, "confirmed": true, "preferences": ["more_ram", "lower_price"]}
```

A boolean `confirmed: true` must be passed explicitly; missing, `false`, string, or number are all rejected. PUT `expected_revision` is a non-negative integer; strings, booleans, or decimals are not accepted; the cap is 9007199254740990 so the returned new version is still a JavaScript safe integer. `preferences` is a required array; an empty array may be explicitly saved, but DELETE better expresses forgetting preferences.

Initial GET returns:

```json
{"category": "laptop", "revision": 0, "preferences": [], "updated_at": null}
```

The first write has version 1; later successful writes/deletes strictly increase the version. `updated_at` is UTC ISO 8601. DELETE has **no JSON request body**, and its version is passed only via query parameter. GET/PUT accept no query params; DELETE accepts only one `expected_revision`; unknown fields, duplicate params, `owner_id`, `category`, `note`, budget fields, etc. all return 422. Responses contain no owner or database info.

- 409: `{"detail":{"code":"preference_revision_conflict"}}`. GET again, and retry with the new version after user confirmation; never silently replay to overwrite another window's change.
- 422: `{"detail":{"code":"invalid_preference_request"}}`. Invalid input is not reflected back.
- 503: `{"detail":{"code":"preference_storage_unavailable"}}`. No driver errors, connection strings, or credentials are returned.

## Storage and lifecycle

`PreferenceStore(database_url=..., owner_id=...)` is created by the server and bound to an owner; requests cannot choose the owner. The default owner is `local-user`, and by default it uses project `.data/preferences.sqlite3`, separate from the business database and LangGraph checkpoints.

```python
from worthpilot.preference_api import create_preference_router
from worthpilot.preferences import PreferenceStore

store = PreferenceStore(database_url="sqlite:////absolute/local/path/preferences.sqlite3")
app.include_router(create_preference_router(store))
```

The parent app calls `store.create_schema()` in the lifespan startup and `store.close()` on exit. Importing the module creates no engine, directory, or table; constructing the store only creates a lazy engine and does not connect. `create_schema()` creates the SQLite parent directory and the separate `preferences` table, modifies no existing business tables, and starts no database service. Schema initialization is repeatable; this is explicit initialization of a separate new table, not the existing business Alembic migration. Future changes to that table need an explicit migration; `create_schema()` is not responsible for upgrading old columns.

You may call `get(category="laptop")`, `save(preferences, expected_revision=N, confirmed=True, category="laptop")`, `delete(expected_revision=N, category="laptop")` directly. The repository's composite primary key is `(owner_id, category)`; every read/write includes both conditions; repository tests cover other internal categories, while the public API is fixed to laptop. MySQL primary keys use a case-sensitive collation so different owners are not merged by default case-insensitive collations.

Concurrency uses database conditional writes, not process locks: the initial INSERT is bound by the composite primary key; later UPDATEs must match the current revision. Concurrent same-version operations let exactly one succeed and others report conflict. Versions never reset to zero; deletion sets persisted content to `[]`, keeping a tombstone with owner, category, new version, and update time. Even without a prior record, a successful DELETE creates an empty tombstone at version 1, preventing an old revision 0 write from restoring deleted content. Repeated DELETE must use the new version. There is no history table of old preferences.

Deletion here is logical content deletion of the current database record; it does not promise physical erase of SQLite pages, MySQL logs, disk snapshots, or external backups. Do not put database files or URLs with credentials into version control; if backups are needed, the runtime environment manages backup lifecycle and access, and restoring a stale backup may also restore old state.

Owner isolation is a repository boundary, not authentication. This app is still a loopback local single-user app; public/multi-user deployment needs real authentication, authorization, CSRF/origin protection, and an independent security review. This router relies on the parent app's existing local request protection and does not claim multi-tenant security on its own.

## Optional MySQL

MySQL is used only when a `mysql+pymysql` URL is explicitly configured; no auto-detection, fallback, or remote service startup. Default SQLite needs no MySQL driver. Explicitly install the locked optional dependency:

```sh
uv sync --project backend --extra mysql
```

`backend/pyproject.toml`'s `mysql` extra pins `pymysql==1.2.0`, and `backend/uv.lock` stores the resolution. The URL format is `mysql+pymysql://USER:PASSWORD@HOST:3306/DATABASE?charset=utf8mb4`; credentials should be injected via local secure config, special characters URL-encoded, and not copied into logs or docs. The database/account is prepared by the user; this module only creates tables on explicit initialization. MySQL tables require InnoDB, and the account needs create-table and read/write permissions on the target schema. Production connections also need TLS, least privilege, and a backup policy per deployment needs. If the server auth plugin needs extra crypto support, review and install separately per PyMySQL official install docs; this extra does not bundle an RSA dependency by default.

Official references checked 2026-12-23:

- SQLAlchemy MySQL/PyMySQL URL, InnoDB, and dialect support: `https://docs.sqlalchemy.org/en/20/dialects/mysql.html#module-sqlalchemy.dialects.mysql.pymysql`
- PyMySQL install/auth dependencies: `https://pymysql.readthedocs.io/en/latest/user/installation.html`
- PyMySQL pinned release metadata: `https://pypi.org/project/PyMySQL/1.2.0/`

MySQL dialect compilation and lazy-connection tests can run offline; passing them does not equal a live MySQL integration pass. This implementation did not access or start a real MySQL and does not claim integration acceptance.

## Verification

Offline tests cover: lazy import/construction, restart persistence, owner/category isolation, concurrent first write/update/delete at the same version, stale versions, tombstone ABA protection, explicit consent, SQL/HTML injection strings, extra fields, overly long and duplicate preferences, HTTP contract, error redaction, and engine disposal.

```sh
cd backend
WP_RUN_MYSQL_PREFERENCES_TESTS=0 .venv/bin/pytest tests/test_preferences.py -q
.venv/bin/ruff check src/worthpilot/preferences.py src/worthpilot/preference_api.py tests/test_preferences.py
```

Live MySQL integration tests are skipped by default and run only when both `WP_RUN_MYSQL_PREFERENCES_TESTS=1` and a dedicated `WP_TEST_MYSQL_PREFERENCES_URL` are set; the database name must end with `_test`. Do not use the business DB DSN. Tests only create/clean records for a unique random test owner and do not delete tables or other owners' data. Without a dedicated test DSN they stay skipped; SQLite test results must not be written as a MySQL acceptance pass.
