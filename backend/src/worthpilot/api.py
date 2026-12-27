import asyncio
import json
import logging
import threading
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import Field, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from worthpilot.auth import AccountStore, AuthError
from worthpilot.chat import MAX_MESSAGE_LENGTH, handle_message
from worthpilot.config import Settings
from worthpilot.consent import ConsentType
from worthpilot.consent import decide_from_reply as decide_consent_reply
from worthpilot.consent import response_text as consent_response_text
from worthpilot.domain import TERMINAL, Contract, ShoppingRequest
from worthpilot.jd_fallback import complete_jd_browser_consent
from worthpilot.memory import MemoryStore
from worthpilot.monitoring import MetricsRegistry, install_redaction
from worthpilot.persistence import Conflict, NotFound, Repository
from worthpilot.pipeline import PLAN
from worthpilot.research import complete_research_consent

logger = logging.getLogger("worthpilot.api")


class SubmitRequest(Contract):
    expected_revision: int = Field(ge=0)
    request: ShoppingRequest


class PriceObservationRequest(Contract):
    source: str = Field(min_length=1, max_length=64)
    source_item_id: str = Field(min_length=1, max_length=256)
    market: str = Field(min_length=1, max_length=32)
    currency: Literal["USD", "CNY"]
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    observed_on: date | None = None
    category: str = Field(default="laptop", min_length=1, max_length=32)
    title: str | None = Field(default=None, max_length=300)


class ConsentRequest(Contract):
    type: ConsentType
    scope: dict = Field(default_factory=dict)


class ConsentDecisionRequest(Contract):
    allowed: bool


class ConsentReplyRequest(Contract):
    message: str = Field(min_length=1, max_length=2000)


class WatchRequest(Contract):
    title: str | None = Field(default=None, max_length=300)
    source: str = Field(min_length=1, max_length=64)
    source_item_id: str = Field(min_length=1, max_length=256)
    market: Literal["EBAY_US", "SHOP_US", "JD_CN", "BESTBUY_US", "PDD_CN", "TAOBAO_CN"]
    currency: Literal["USD", "CNY"]
    url: str = Field(min_length=1, max_length=2048)
    target_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    expires_at: datetime | None = None
    session_id: str | None = Field(default=None, max_length=64)


class WatchUpdateRequest(Contract):
    target_price: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    expires_at: datetime | None = None


class RunActionRequest(Contract):
    kind: Literal["clarification_answered", "authorization_confirmed"]
    answers: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def check_answers(self):
        text = self.answers.strip()
        if self.kind == "clarification_answered" and not text:
            raise ValueError("Clarification answers must not be empty")
        if self.kind == "authorization_confirmed" and text:
            raise ValueError("Authorization confirmation does not accept answers")
        return self


class RegisterRequest(Contract):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    display_name: str = Field(default="", max_length=80)
    device_name: str = Field(default="", max_length=80)


class LoginRequest(Contract):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    device_name: str = Field(default="", max_length=80)


class ProfileRequest(Contract):
    display_name: str = Field(max_length=80)


class PersonalizationRequest(Contract):
    enabled: bool


class MemoryCreateRequest(Contract):
    kind: Literal["owned_device", "brand_taboo", "long_term_use", "preference"]
    value: str = Field(min_length=1, max_length=200)
    source: Literal["user_stated", "inferred", "confirmed"] = "user_stated"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    status: Literal["active", "pending_confirmation"] = "active"
    category: str | None = Field(default=None, max_length=32)


class MemoryUpdateRequest(Contract):
    value: str | None = Field(default=None, max_length=200)
    status: Literal["active", "pending_confirmation"] | None = None


class MessageRequest(Contract):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)


class LocalRequestGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        origin = headers.get(b"origin", b"").decode(errors="replace")
        if origin:
            try:
                parsed = urlsplit(origin)
                allowed = parsed.hostname in {"127.0.0.1", "localhost"} and parsed.scheme == "http"
            except ValueError:
                allowed = False
            if not allowed:
                response = JSONResponse(
                    {"detail": "Only local workbench access is allowed"}, status_code=403
                )
                return await response(scope, receive, send)
        if scope["method"] in {"POST", "PUT", "PATCH"}:
            messages = []
            size = 0
            while True:
                message = await receive()
                size += len(message.get("body", b""))
                if size > 16_384:
                    response = JSONResponse(
                        {"detail": "Request exceeds the 16 KB limit"}, status_code=413
                    )
                    return await response(scope, receive, send)
                messages.append(message)
                if not message.get("more_body", False):
                    break

            async def replay():
                return messages.pop(0) if messages else await receive()

            return await self.app(scope, replay, send)
        return await self.app(scope, receive, send)


class MetricsMiddleware:
    """Count requests, server errors and latency for the metrics endpoint."""

    def __init__(self, app, registry: MetricsRegistry | None = None):
        self.app = app
        self.registry = registry or MetricsRegistry()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        import time

        started = time.perf_counter()
        status = {"code": 500}
        failed = False

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            failed = True
            raise
        finally:
            self.registry.inc("requests_total")
            self.registry.observe("request_seconds", time.perf_counter() - started)
            if failed or status["code"] >= 500:
                self.registry.inc("server_errors")


def create_app(
    settings: Settings | None = None,
    repository: Repository | None = None,
    metrics: MetricsRegistry | None = None,
) -> FastAPI:
    from worthpilot.evaluation import evaluate as evaluate_regression
    from worthpilot.preference_api import create_preference_router
    from worthpilot.preferences import PreferenceStore

    configuration = settings or Settings()
    registry = metrics or MetricsRegistry()
    store = repository or Repository(configuration.database_url)
    preference_url = (
        configuration.memory_database_url.get_secret_value()
        or f"sqlite:///{configuration.storage / 'preferences.sqlite3'}"
    )
    memory_url = f"sqlite:///{configuration.storage / 'memory.sqlite3'}"
    preference_store = PreferenceStore(preference_url, owner_id=store.owner_id)
    accounts = AccountStore(configuration.database_url)
    cache_lock = threading.Lock()
    repositories: dict[str, Repository] = {store.owner_id: store}
    preference_stores: dict[str, PreferenceStore] = {store.owner_id: preference_store}
    memory_stores: dict[str, MemoryStore] = {}

    def _repo_for(owner: str) -> Repository:
        with cache_lock:
            repo = repositories.get(owner)
            if repo is None:
                repo = Repository(configuration.database_url, owner_id=owner)
                repositories[owner] = repo
            return repo

    def _preferences_for(owner: str) -> PreferenceStore:
        with cache_lock:
            prefs = preference_stores.get(owner)
            if prefs is None:
                prefs = PreferenceStore(preference_url, owner_id=owner)
                prefs.create_schema()
                preference_stores[owner] = prefs
            return prefs

    def _memory_for(owner: str) -> MemoryStore:
        with cache_lock:
            memory = memory_stores.get(owner)
            if memory is None:
                memory = MemoryStore(memory_url, owner_id=owner)
                memory_stores[owner] = memory
            return memory

    def _bearer_token(request: Request) -> str | None:
        header = request.headers.get("authorization")
        if header is None:
            return None
        parts = header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            registry.inc("auth_failures")
            raise HTTPException(401, "Invalid authorization header")
        return parts[1].strip()

    def _account_for(request: Request) -> dict | None:
        token = _bearer_token(request)
        if token is None:
            return None
        account = accounts.authenticate(token)
        if account is None:
            registry.inc("auth_failures")
            raise HTTPException(401, "Invalid or expired session")
        return account

    def _owner_for(request: Request) -> str:
        account = _account_for(request)
        if account is not None:
            return account["id"]
        if configuration.require_auth:
            registry.inc("auth_failures")
            raise HTTPException(401, "Authentication required")
        return store.owner_id

    def _required_owner(request: Request) -> str:
        account = _account_for(request)
        if account is None:
            registry.inc("auth_failures")
            raise HTTPException(401, "Authentication required")
        return account["id"]

    def _repo_dependency(request: Request) -> Repository:
        return _repo_for(_owner_for(request))

    def _memory_dependency(request: Request) -> MemoryStore:
        return _memory_for(_owner_for(request))

    def _preferences_dependency(request: Request) -> PreferenceStore:
        return _preferences_for(_owner_for(request))

    @asynccontextmanager
    async def lifespan(_app):
        from worthpilot.retention import purge_shop_snapshots

        install_redaction(logging.getLogger("worthpilot"))
        await asyncio.to_thread(accounts.create_schema)
        await asyncio.to_thread(purge_shop_snapshots, store, configuration)
        await asyncio.to_thread(preference_store.create_schema)
        try:
            yield
        finally:
            with cache_lock:
                prefs = list(preference_stores.values())
                mems = list(memory_stores.values())
                repos = list(repositories.values())
                preference_stores.clear()
                memory_stores.clear()
                repositories.clear()
            for item in prefs + mems:
                item.close()
            for repo in repos:
                repo.engine.dispose()
            accounts.close()

    app = FastAPI(title="WorthPilot", version="0.1.0", lifespan=lifespan)
    app.add_middleware(LocalRequestGuard)
    app.add_middleware(MetricsMiddleware, registry=registry)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )
    app.state.repository = store
    app.state.metrics = registry
    app.include_router(create_preference_router(_preferences_dependency))

    @app.exception_handler(NotFound)
    async def not_found(_request, _error):
        return JSONResponse({"detail": "Session or run not found"}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_request, error):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(AuthError)
    async def auth_error(_request, error: AuthError):
        statuses = {
            "invalid_email": 422,
            "invalid_password": 422,
            "email_taken": 409,
            "invalid_credentials": 401,
            "account_not_found": 404,
            "token_not_found": 404,
            "storage_unavailable": 503,
        }
        return JSONResponse(
            {"detail": error.code, "message": str(error)},
            status_code=statuses.get(error.code, 400),
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, error):
        fields = [".".join(str(part) for part in issue["loc"]) for issue in error.errors()]
        return JSONResponse(
            {"detail": "Invalid request fields: " + ", ".join(fields)}, status_code=422
        )

    @app.get("/api/v1/health")
    def health():
        store.sessions()
        return {"status": "ok", "worker": "separate_process_not_probed"}

    @app.get("/api/v1/capabilities")
    def capabilities():
        return configuration.public()

    # ----------------------------------------------------------------- auth
    @app.post("/api/v1/auth/register", status_code=201)
    def register(body: RegisterRequest):
        issued = accounts.register(
            body.email,
            body.password,
            display_name=body.display_name,
            device_name=body.device_name,
        )
        logger.info("auth register account=%s", issued["account"]["id"])
        return issued

    @app.post("/api/v1/auth/login")
    def login(body: LoginRequest):
        issued = accounts.login(body.email, body.password, device_name=body.device_name)
        logger.info("auth login account=%s", issued["account"]["id"])
        return issued

    @app.post("/api/v1/auth/logout")
    def logout(request: Request, owner: str = Depends(_required_owner)):
        token = _bearer_token(request)
        logged_out = accounts.logout(token or "")
        return {"logged_out": logged_out, "account_id": owner}

    @app.get("/api/v1/auth/me")
    def me(owner: str = Depends(_required_owner)):
        return {"account": accounts.account(owner), "devices": accounts.tokens(owner)}

    @app.patch("/api/v1/auth/profile")
    def update_profile(body: ProfileRequest, owner: str = Depends(_required_owner)):
        return {"account": accounts.update_profile(owner, body.display_name)}

    @app.post("/api/v1/auth/personalization")
    def set_personalization(body: PersonalizationRequest, owner: str = Depends(_required_owner)):
        account = accounts.set_personalization(owner, body.enabled)
        if not body.enabled:
            _memory_for(owner).clear()
        return {"account": account}

    @app.get("/api/v1/auth/devices")
    def list_devices(owner: str = Depends(_required_owner)):
        return {"devices": accounts.tokens(owner)}

    @app.delete("/api/v1/auth/devices/{token_id}")
    def revoke_device(token_id: str, owner: str = Depends(_required_owner)):
        return {"device": accounts.revoke_token(owner, token_id)}

    @app.get("/api/v1/account/export")
    def export_account(owner: str = Depends(_required_owner)):
        repo = _repo_for(owner)
        preferences = _preferences_for(owner).get()
        return {
            "exported_at": datetime.now(UTC).isoformat(),
            "account": accounts.account(owner),
            "devices": accounts.tokens(owner),
            "data": repo.export_owner(),
            "preferences": preferences.model_dump(mode="json"),
            "memories": _memory_for(owner).export(),
        }

    @app.delete("/api/v1/account")
    def delete_account(owner: str = Depends(_required_owner)):
        repo = _repo_for(owner)
        run_ids = [
            run["id"] for item in repo.sessions() for run in repo.session(item["id"])["runs"]
        ]
        counts = repo.purge_owner()
        checkpoint_path = configuration.storage / "checkpoints.sqlite3"
        if checkpoint_path.exists() and run_ids:
            with SqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
                for run_id in run_ids:
                    saver.delete_thread(run_id)
        deleted_preferences = _preferences_for(owner).purge()
        deleted_memories = _memory_for(owner).purge()
        with cache_lock:
            cached_preferences = preference_stores.pop(owner, None)
            cached_memory = memory_stores.pop(owner, None)
            cached_repo = repositories.pop(owner, None)
        if cached_preferences is not None:
            cached_preferences.close()
        if cached_memory is not None:
            cached_memory.close()
        if cached_repo is not None and cached_repo is not store:
            cached_repo.engine.dispose()
        accounts.delete_account(owner)
        logger.info("account deleted account=%s", owner)
        return {
            "deleted": True,
            "account_id": owner,
            "counts": counts,
            "deleted_preferences": deleted_preferences,
            "deleted_memories": deleted_memories,
            "deleted_runs": len(run_ids),
        }

    # --------------------------------------------------------------- memory
    @app.get("/api/v1/memories")
    def list_memories(
        status: Annotated[Literal["active", "pending_confirmation"] | None, Query()] = None,
        memory: MemoryStore = Depends(_memory_dependency),
    ):
        try:
            return {"memories": memory.list(status)}
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/v1/memories", status_code=201)
    def add_memory(body: MemoryCreateRequest, memory: MemoryStore = Depends(_memory_dependency)):
        try:
            return memory.add(
                kind=body.kind,
                value=body.value,
                source=body.source,
                confidence=body.confidence,
                status=body.status,
                category=body.category,
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/v1/memories/recall")
    def recall_memories(
        q: Annotated[str, Query(min_length=1, max_length=500)],
        limit: Annotated[int, Query(ge=1, le=20)] = 4,
        memory: MemoryStore = Depends(_memory_dependency),
    ):
        return {"memories": memory.recall(q, limit)}

    @app.get("/api/v1/memories/{memory_id}")
    def get_memory(memory_id: str, memory: MemoryStore = Depends(_memory_dependency)):
        try:
            return memory.get(memory_id)
        except NotFound:
            raise HTTPException(404, "Memory not found") from None

    @app.post("/api/v1/memories/{memory_id}/confirm")
    def confirm_memory(memory_id: str, memory: MemoryStore = Depends(_memory_dependency)):
        try:
            return memory.confirm(memory_id)
        except NotFound:
            raise HTTPException(404, "Memory not found") from None

    @app.patch("/api/v1/memories/{memory_id}")
    def update_memory(
        memory_id: str,
        body: MemoryUpdateRequest,
        memory: MemoryStore = Depends(_memory_dependency),
    ):
        fields = body.model_fields_set
        if not fields:
            raise HTTPException(422, "Provide at least one memory field to update")
        if "value" in fields and body.value is None:
            raise HTTPException(422, "Memory value cannot be null")
        if "status" in fields and body.status is None:
            raise HTTPException(422, "Memory status cannot be null")
        try:
            return memory.update(memory_id, value=body.value, status=body.status)
        except NotFound:
            raise HTTPException(404, "Memory not found") from None
        except Conflict as error:
            raise HTTPException(409, str(error)) from None
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.delete("/api/v1/memories/{memory_id}")
    def delete_memory(memory_id: str, memory: MemoryStore = Depends(_memory_dependency)):
        try:
            return memory.delete(memory_id)
        except NotFound:
            raise HTTPException(404, "Memory not found") from None

    @app.delete("/api/v1/memories")
    def clear_memories(memory: MemoryStore = Depends(_memory_dependency)):
        return {"deleted": memory.clear()}

    # --------------------------------------------------------------- metrics
    @app.get("/api/v1/metrics")
    def metrics_snapshot(request: Request):
        _owner_for(request)
        return registry.snapshot()

    @app.get("/api/v1/evaluation/regression")
    def evaluation_regression(request: Request):
        _owner_for(request)
        return evaluate_regression()

    # -------------------------------------------------------------- sessions
    @app.get("/api/v1/sessions")
    def list_sessions(repo: Repository = Depends(_repo_dependency)):
        return repo.sessions()

    @app.post("/api/v1/sessions", status_code=201)
    def create_session(repo: Repository = Depends(_repo_dependency)):
        return repo.create_session()

    @app.get("/api/v1/sessions/{session_id}")
    def get_session(session_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.session(session_id)

    @app.delete("/api/v1/sessions/{session_id}", status_code=204)
    def delete_session(session_id: str, repo: Repository = Depends(_repo_dependency)):
        run_ids = repo.delete_session(session_id)
        checkpoint_path = configuration.storage / "checkpoints.sqlite3"
        if checkpoint_path.exists():
            with SqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
                for run_id in run_ids:
                    saver.delete_thread(run_id)

    @app.post("/api/v1/sessions/{session_id}/messages", status_code=201)
    def post_message(
        session_id: str,
        body: MessageRequest,
        request: Request,
        repo: Repository = Depends(_repo_dependency),
    ):
        owner = _owner_for(request)
        memory: MemoryStore | None = None
        account = _account_for(request)
        if account is None or account.get("personalization_enabled", True):
            memory = _memory_for(owner)
        try:
            result = handle_message(
                repo, configuration, session_id, body.message, memory_store=memory
            )
        except NotFound:
            raise HTTPException(404, "Session or run not found") from None
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if result.get("kind") == "run_created" and not result.get("duplicate"):
            registry.inc("runs_created")
        return result

    @app.post("/api/v1/sessions/{session_id}/runs", status_code=201)
    def submit(
        session_id: str,
        body: SubmitRequest,
        idempotency_key: str = Header(min_length=8, max_length=128),
        repo: Repository = Depends(_repo_dependency),
    ):
        created = repo.submit(
            session_id,
            body.expected_revision,
            body.request,
            idempotency_key,
            configuration.data_mode,
            configuration.model_mode,
            configuration.demo_scenario,
            configuration.for_market(body.request.market).blockers(),
            configuration.agent_engine,
        )
        if created["status"] == "queued":
            registry.inc("runs_created")
        return created

    @app.get("/api/v1/runs/{run_id}")
    def get_run(run_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.run(run_id)

    @app.get("/api/v1/runs/{run_id}/execution")
    def execution(run_id: str, repo: Repository = Depends(_repo_dependency)):
        return {"records": repo.execution(run_id)}

    @app.get("/api/v1/runs/{run_id}/plan")
    def get_plan(run_id: str, repo: Repository = Depends(_repo_dependency)):
        run = repo.run(run_id)
        if run["agent_engine"] == "dag":
            plans = [row["payload"] for row in repo.execution(run_id) if row["kind"] == "plan"]
            return {"kind": "dag", "steps": plans[-1]["steps"] if plans else [], "rounds": plans}
        if run["model_mode"] == "live":
            return {
                "kind": "bounded_agent",
                "steps": [
                    {
                        "step_id": "search",
                        "tool_name": "search_catalog",
                        "depends_on": [],
                        "goal": (
                            "Model chooses the query; up to two searches. "
                            "These are allowed actions, not a pre-generated DAG"
                        ),
                    },
                    {
                        "step_id": "details",
                        "tool_name": "get_product + compare",
                        "depends_on": ["search"],
                        "goal": (
                            "Model selects products; save exact-SKU evidence "
                            "and verify deterministically"
                        ),
                    },
                    {
                        "step_id": "finish",
                        "tool_name": "review + publish",
                        "depends_on": ["details"],
                        "goal": (
                            "Model reviews observations; publish only IDs with valid evidence "
                            "that pass hard constraints"
                        ),
                    },
                ],
            }
        return {"kind": "fixed_m1", "steps": PLAN}

    @app.post("/api/v1/runs/{run_id}/cancel")
    def cancel_run(run_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.cancel(run_id)

    @app.post("/api/v1/runs/{run_id}/actions", status_code=201)
    def act_on_run(
        run_id: str,
        body: RunActionRequest,
        idempotency_key: str = Header(min_length=8, max_length=128),
        repo: Repository = Depends(_repo_dependency),
    ):
        return repo.act(run_id, idempotency_key, body.kind, body.answers)

    @app.get("/api/v1/prices")
    def price_series(repo: Repository = Depends(_repo_dependency)):
        return {"series": repo.price_series()}

    @app.get("/api/v1/prices/history")
    def price_history(
        source: Annotated[str, Query(min_length=1, max_length=64)],
        source_item_id: Annotated[str, Query(min_length=1, max_length=256)],
        repo: Repository = Depends(_repo_dependency),
    ):
        return {"observations": repo.price_observations(source, source_item_id)}

    @app.post("/api/v1/prices/observations", status_code=201)
    def record_price(body: PriceObservationRequest, repo: Repository = Depends(_repo_dependency)):
        return repo.record_price(
            source=body.source,
            source_item_id=body.source_item_id,
            market=body.market,
            currency=body.currency,
            price=body.price,
            observed_on=body.observed_on.isoformat() if body.observed_on else None,
            category=body.category,
            title=body.title,
        )

    @app.get("/api/v1/prices/timing")
    def price_timing(
        source: Annotated[str, Query(min_length=1, max_length=64)],
        source_item_id: Annotated[str, Query(min_length=1, max_length=256)],
        current_price: Annotated[Decimal, Query(ge=0)],
        category: Annotated[str | None, Query(max_length=32)] = None,
        repo: Repository = Depends(_repo_dependency),
    ):
        return repo.timing(source, source_item_id, current_price, category)

    @app.get("/api/v1/sessions/{session_id}/consents")
    def list_consents(session_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.consents(session_id)

    @app.post("/api/v1/sessions/{session_id}/consents", status_code=201)
    def request_consent(
        session_id: str, body: ConsentRequest, repo: Repository = Depends(_repo_dependency)
    ):
        return repo.request_consent(session_id, body.type, body.scope)

    @app.post("/api/v1/sessions/{session_id}/consent-reply")
    def consent_reply(
        session_id: str, body: ConsentReplyRequest, repo: Repository = Depends(_repo_dependency)
    ):
        repo.session(session_id)
        decision, consent = decide_consent_reply(repo, session_id, body.message)
        payload = {
            "decision": decision,
            "consent": consent,
            "reply": consent_response_text(decision),
        }
        if decision == "allow" and consent is not None and consent["type"] == "xhs_research":
            payload.update(complete_research_consent(repo, configuration, consent))
        elif decision == "allow" and consent is not None and consent["type"] == "jd_browser_access":
            payload.update(complete_jd_browser_consent(repo, configuration, consent))
        return payload

    @app.get("/api/v1/consents/{consent_id}")
    def get_consent(consent_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.consent(consent_id)

    @app.post("/api/v1/consents/{consent_id}/decision")
    def decide_consent(
        consent_id: str,
        body: ConsentDecisionRequest,
        repo: Repository = Depends(_repo_dependency),
    ):
        return repo.decide_consent(consent_id, body.allowed, source="api")

    @app.post("/api/v1/consents/{consent_id}/revoke")
    def revoke_consent(consent_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.revoke_consent(consent_id)

    @app.get("/api/v1/watches")
    def list_watches(
        status: Annotated[
            Literal["active", "paused", "expired", "cancelled"] | None, Query()
        ] = None,
        repo: Repository = Depends(_repo_dependency),
    ):
        return repo.watches(status)

    @app.post("/api/v1/watches", status_code=201)
    def create_watch(body: WatchRequest, repo: Repository = Depends(_repo_dependency)):
        try:
            return repo.create_watch(
                title=body.title,
                source=body.source,
                source_item_id=body.source_item_id,
                market=body.market,
                currency=body.currency,
                url=body.url,
                target_price=body.target_price,
                expires_at=body.expires_at,
                session_id=body.session_id,
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/v1/watches/{watch_id}")
    def get_watch(watch_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.watch(watch_id)

    @app.patch("/api/v1/watches/{watch_id}")
    def update_watch(
        watch_id: str, body: WatchUpdateRequest, repo: Repository = Depends(_repo_dependency)
    ):
        fields = body.model_fields_set
        if not fields:
            raise HTTPException(422, "Provide at least one watch field to update")
        changes: dict = {}
        if "target_price" in fields:
            if body.target_price is None:
                raise HTTPException(422, "Target price cannot be null")
            changes["target_price"] = body.target_price
        if "expires_at" in fields:
            changes["expires_at"] = body.expires_at
        try:
            return repo.update_watch(watch_id, **changes)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/v1/watches/{watch_id}/pause")
    def pause_watch(watch_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.pause_watch(watch_id)

    @app.post("/api/v1/watches/{watch_id}/resume")
    def resume_watch(watch_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.resume_watch(watch_id)

    @app.post("/api/v1/watches/{watch_id}/cancel")
    def cancel_watch(watch_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.cancel_watch(watch_id)

    @app.get("/api/v1/watches/{watch_id}/notifications")
    def watch_notifications(watch_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.notifications(watch_id)

    @app.get("/api/v1/notifications")
    def list_notifications(repo: Repository = Depends(_repo_dependency)):
        return repo.notifications()

    @app.get("/api/v1/runs/{run_id}/evidence")
    def get_evidence(run_id: str, repo: Repository = Depends(_repo_dependency)):
        return repo.evidence(run_id)

    @app.get("/api/v1/runs/{run_id}/report")
    def get_report(run_id: str, repo: Repository = Depends(_repo_dependency)):
        run = repo.run(run_id)
        if not run["report"]:
            raise HTTPException(409, "Report is not ready; check the run status and evidence")
        return run["report"]

    @app.get("/api/v1/runs/{run_id}/events")
    def get_events(
        run_id: str,
        repo: Repository = Depends(_repo_dependency),
        after: int = Query(default=0, ge=0),
    ):
        return repo.events(run_id, after)

    @app.get("/api/v1/runs/{run_id}/stream")
    async def stream(
        run_id: str,
        request: Request,
        after: int = Query(default=0, ge=0),
        last_event_id: str | None = Header(default=None),
    ):
        repo = await asyncio.to_thread(_repo_dependency, request)
        await asyncio.to_thread(repo.run, run_id)
        try:
            last_cursor = int(last_event_id or 0)
        except ValueError as error:
            raise HTTPException(422, "Event cursor must be a nonnegative integer") from error
        if last_cursor < 0:
            raise HTTPException(422, "Event cursor must be a nonnegative integer")
        cursor = max(after, last_cursor)

        async def generate():
            nonlocal cursor
            while not await request.is_disconnected():
                try:
                    run = await asyncio.to_thread(repo.run, run_id)
                    events = await asyncio.to_thread(repo.events, run_id, cursor)
                except NotFound:
                    return
                for item in events:
                    cursor = item["id"]
                    payload = json.dumps(item, ensure_ascii=False)
                    yield f"id: {cursor}\nevent: run_event\ndata: {payload}\n\n"
                if run["status"] in TERMINAL | {"waiting_for_input"} and len(events) < 200:
                    return
                yield ": heartbeat\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()
