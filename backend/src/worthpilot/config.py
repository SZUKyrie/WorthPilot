import json
import os
import re
import stat
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]
DAG_ACCEPTANCE_CHECKS = (
    "live_run",
    "model_plan",
    "reference_plan",
    "shop_evidence",
    "model_review",
    "published_report",
    "answer_audit",
    "authorized_budget",
)
DAG_ACCEPTANCE_MAX_BYTES = 2_000_000


def _receipt_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate receipt field")
        result[key] = value
    return result


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WP_", env_file=ROOT / ".env", extra="ignore")

    data_mode: Literal["demo", "live"] = "demo"
    model_mode: Literal["scripted", "live"] = "scripted"
    agent_engine: Literal["dag", "action_loop"] = "dag"
    require_auth: bool = False
    memory_database_url: SecretStr = SecretStr("")
    allow_live_cache: bool = False
    max_reviews: int = Field(default=3, ge=1, le=3)
    max_replans: int = Field(default=2, ge=0, le=2)
    max_concurrency: int = Field(default=3, ge=1, le=3)
    data_dir: Path = ROOT / ".data"
    demo_scenario: Literal["normal", "source_failure", "partial", "stale", "empty"] = "normal"
    model_provider: Literal["openai", "wanqing"] = "openai"
    model_name: str = ""
    model_base_url: str = "https://api.openai.com/v1"
    model_api_key_env: str = "OPENAI_API_KEY"
    codex_config: Path | None = None
    live_source: Literal["ebay", "shop", "jd", "bestbuy", "pdd", "taobao"] = "ebay"
    allow_shop_calls: bool = False
    openai_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="OPENAI_API_KEY")
    allow_model_calls: bool = False
    ebay_access_token: SecretStr = Field(
        default=SecretStr(""), validation_alias="EBAY_ACCESS_TOKEN"
    )
    ebay_client_id: SecretStr = Field(default=SecretStr(""), validation_alias="EBAY_CLIENT_ID")
    ebay_client_secret: SecretStr = Field(
        default=SecretStr(""), validation_alias="EBAY_CLIENT_SECRET"
    )
    ebay_environment: Literal["production", "sandbox"] = "production"
    ebay_access_approved: bool = False
    ebay_storage_approved: bool = False
    allow_ebay_calls: bool = False
    bestbuy_api_key: SecretStr = Field(default=SecretStr(""), validation_alias="BESTBUY_API_KEY")
    bestbuy_access_approved: bool = False
    bestbuy_storage_approved: bool = False
    allow_bestbuy_calls: bool = False
    jd_app_key: SecretStr = Field(default=SecretStr(""), validation_alias="JD_APP_KEY")
    jd_app_secret: SecretStr = Field(default=SecretStr(""), validation_alias="JD_APP_SECRET")
    jd_access_token: SecretStr = Field(default=SecretStr(""), validation_alias="JD_ACCESS_TOKEN")
    jd_endpoint: Literal["https://api.jd.com/routerjson"] | None = None
    jd_scene2_approved: bool = False
    jd_access_approved: bool = False
    jd_storage_approved: bool = False
    allow_jd_calls: bool = False
    allow_jd_browser_calls: bool = False
    jd_browser_chrome_path: str = ""
    jd_browser_min_interval_seconds: float = Field(default=8.0, ge=8.0, le=60.0)
    jd_browser_jitter_seconds: float = Field(default=4.0, ge=0.0, le=4.0)
    jd_browser_cache_ttl_seconds: float = Field(default=300.0, ge=300.0, le=3600.0)
    jd_browser_timeout_seconds: float = Field(default=30.0, gt=0, le=60.0)
    pdd_client_id: SecretStr = Field(default=SecretStr(""), validation_alias="PDD_CLIENT_ID")
    pdd_client_secret: SecretStr = Field(
        default=SecretStr(""), validation_alias="PDD_CLIENT_SECRET"
    )
    pdd_access_approved: bool = False
    pdd_storage_approved: bool = False
    allow_pdd_calls: bool = False
    taobao_app_key: SecretStr = Field(default=SecretStr(""), validation_alias="TAOBAO_APP_KEY")
    taobao_app_secret: SecretStr = Field(
        default=SecretStr(""), validation_alias="TAOBAO_APP_SECRET"
    )
    taobao_adzone_id: SecretStr = Field(default=SecretStr(""), validation_alias="TAOBAO_ADZONE_ID")
    taobao_access_approved: bool = False
    taobao_storage_approved: bool = False
    allow_taobao_calls: bool = False
    xhs_mcp_url: str = ""
    xhs_mcp_token: SecretStr = Field(default=SecretStr(""), validation_alias="XHS_MCP_TOKEN")
    allow_xhs_calls: bool = False
    xhs_access_approved: bool = False
    xhs_storage_approved: bool = False
    max_tool_calls: int = Field(default=12, ge=1, le=12)
    max_model_calls: int = Field(default=4, ge=1, le=6)
    model_timeout_seconds: float = Field(default=45, gt=0, le=45)
    tool_timeout_seconds: float = Field(default=15, gt=0, le=15)
    run_timeout_seconds: float = Field(default=120, gt=0, le=120)
    lease_seconds: float = Field(default=30, gt=0, le=120)
    watch_interval_seconds: float = Field(default=60, gt=0, le=3600)

    @property
    def storage(self) -> Path:
        return self.data_dir if self.data_dir.is_absolute() else ROOT / self.data_dir

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.storage / 'business.sqlite3'}"

    def ebay_oauth_configured(self) -> bool:
        return bool(
            self.ebay_client_id.get_secret_value() and self.ebay_client_secret.get_secret_value()
        )

    def data_blockers(self) -> list[str]:
        reasons = []
        if self.data_mode == "live" and self.live_source == "shop":
            if not self.allow_shop_calls:
                reasons.append("Shop anonymous read-only catalog calls are not explicitly enabled")
        if self.data_mode == "live" and self.live_source == "ebay":
            if not self.ebay_access_token.get_secret_value() and not self.ebay_oauth_configured():
                reasons.append("Missing EBAY_ACCESS_TOKEN or EBAY_CLIENT_ID/EBAY_CLIENT_SECRET")
            if not self.ebay_access_approved:
                reasons.append(
                    "eBay access permission for the selected environment is not confirmed"
                )
            if not self.ebay_storage_approved:
                reasons.append(
                    "eBay data-storage permission and local retention policy are not confirmed"
                )
            if not self.allow_ebay_calls:
                reasons.append("eBay network calls are not explicitly enabled")
        if self.data_mode == "live" and self.live_source == "jd":
            reasons.extend(self.jd_config().blockers())
        if self.data_mode == "live" and self.live_source == "bestbuy":
            reasons.extend(self.bestbuy_config().blockers())
        if self.data_mode == "live" and self.live_source == "pdd":
            reasons.extend(self.pdd_config().blockers())
        if self.data_mode == "live" and self.live_source == "taobao":
            reasons.extend(self.taobao_config().blockers())
        return reasons

    def bestbuy_config(self):
        from worthpilot.bestbuy import BestBuyConfig

        return BestBuyConfig(
            api_key=self.bestbuy_api_key,
            allow_calls=self.allow_bestbuy_calls,
            access_approved=self.bestbuy_access_approved,
            storage_approved=self.bestbuy_storage_approved,
            timeout_seconds=self.tool_timeout_seconds,
            max_http_requests=self.max_tool_calls,
        )

    def pdd_config(self):
        from worthpilot.pdd import PddConfig

        return PddConfig(
            client_id=self.pdd_client_id,
            client_secret=self.pdd_client_secret,
            allow_calls=self.allow_pdd_calls,
            access_approved=self.pdd_access_approved,
            storage_approved=self.pdd_storage_approved,
            timeout_seconds=self.tool_timeout_seconds,
            max_http_requests=self.max_tool_calls,
        )

    def taobao_config(self):
        from worthpilot.taobao import TaobaoConfig

        return TaobaoConfig(
            app_key=self.taobao_app_key,
            app_secret=self.taobao_app_secret,
            adzone_id=self.taobao_adzone_id,
            allow_calls=self.allow_taobao_calls,
            access_approved=self.taobao_access_approved,
            storage_approved=self.taobao_storage_approved,
            timeout_seconds=self.tool_timeout_seconds,
            max_http_requests=self.max_tool_calls,
        )

    def jd_config(self):
        from worthpilot.jd import JdConfig

        return JdConfig(
            endpoint=self.jd_endpoint,
            app_key=self.jd_app_key,
            app_secret=self.jd_app_secret,
            access_token=self.jd_access_token,
            allow_calls=self.allow_jd_calls,
            access_approved=self.jd_access_approved,
            scene2_approved=self.jd_scene2_approved,
            storage_approved=self.jd_storage_approved,
            timeout_seconds=self.tool_timeout_seconds,
            max_http_requests=self.max_tool_calls,
        )

    def jd_browser_config(self):
        from worthpilot.jd_browser import JdBrowserConfig

        return JdBrowserConfig(
            enabled=self.allow_jd_browser_calls,
            profile_dir=self.storage / "jd-browser-profile",
            chrome_path=self.jd_browser_chrome_path or None,
            min_interval_seconds=self.jd_browser_min_interval_seconds,
            jitter_seconds=self.jd_browser_jitter_seconds,
            cache_ttl_seconds=self.jd_browser_cache_ttl_seconds,
            timeout_seconds=self.jd_browser_timeout_seconds,
        )

    def jd_browser_blockers(self) -> list[str]:
        return self.jd_browser_config().blockers()

    def model_blockers(self) -> list[str]:
        reasons = []
        if self.model_mode == "live":
            try:
                self.model_connection()
            except (ValueError, OSError, KeyError, TypeError):
                reasons.append(
                    "Model configuration or credentials are missing: check the explicit "
                    "configuration file, Responses protocol and credential environment variables"
                )
            if not self.allow_model_calls:
                reasons.append("Potentially billable model calls are not explicitly allowed")
        return reasons

    def blockers(self) -> list[str]:
        return self.data_blockers() + self.model_blockers()

    def for_market(self, market: str | None) -> "Settings":
        if self.data_mode != "live" or market is None:
            return self
        sources = {
            "SHOP_US": "shop",
            "EBAY_US": "ebay",
            "JD_CN": "jd",
            "BESTBUY_US": "bestbuy",
            "PDD_CN": "pdd",
            "TAOBAO_CN": "taobao",
        }
        if market not in sources:
            raise ValueError("Unsupported market")
        return self.model_copy(update={"live_source": sources[market]})

    def experience_blockers(self) -> list[str]:
        reasons = []
        if not self.xhs_mcp_url.strip():
            reasons.append("A user-controlled Xiaohongshu MCP service URL is not configured")
        if not self.allow_xhs_calls:
            reasons.append("Read-only access to public Xiaohongshu notes is not explicitly enabled")
        if not self.xhs_access_approved or not self.xhs_storage_approved:
            reasons.append(
                "Permission to access public Xiaohongshu content and store short excerpts "
                "is not confirmed"
            )
        try:
            self.xhs_config()
        except ValueError:
            reasons.append("Xiaohongshu MCP URL, service token or timeout configuration is invalid")
        return reasons

    def xhs_config(self):
        from worthpilot.xiaohongshu import XhsConfig

        return XhsConfig(
            enabled=self.allow_xhs_calls,
            mcp_url=self.xhs_mcp_url or None,
            access_approved=self.xhs_access_approved,
            storage_approved=self.xhs_storage_approved,
            auth_token=self.xhs_mcp_token,
            timeout_seconds=self.tool_timeout_seconds,
            operation_timeout_seconds=min(45, self.run_timeout_seconds),
            max_http_requests=self.max_tool_calls,
        )

    def acceptance(self) -> dict | None:
        filename = ROOT / ".data" / "live-acceptance" / "receipt.json"
        try:
            if filename.stat().st_size > 2_000_000:
                return None
            receipt = json.loads(filename.read_text())
            if receipt.get("status") != "passed" or receipt.get("source") != "shop_catalog":
                return None
            return {
                key: receipt.get(key)
                for key in (
                    "status",
                    "finished_at",
                    "model_calls",
                    "tool_calls",
                    "run_status",
                    "run_id",
                )
            }
        except (OSError, ValueError, AttributeError):
            return None

    def _dag_acceptance_receipt(self) -> dict | None:
        filename = ROOT / ".data" / "dag-live-acceptance" / "receipt.json"
        try:
            if filename.resolve() != filename:
                return None
            descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as source:
                metadata = os.fstat(source.fileno())
                if (
                    not stat.S_ISREG(metadata.st_mode)
                    or metadata.st_size > DAG_ACCEPTANCE_MAX_BYTES
                ):
                    return None
                content = source.read(DAG_ACCEPTANCE_MAX_BYTES + 1)
            if len(content) > DAG_ACCEPTANCE_MAX_BYTES:
                return None
            receipt = json.loads(content.decode("utf-8"), object_pairs_hook=_receipt_object)
            if not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int:
                return None
            expected = {
                "schema_version": 1,
                "agent_engine": "dag",
                "data_mode": "live",
                "model_mode": "live",
                "source": "shop_catalog",
            }
            if any(receipt.get(key) != value for key, value in expected.items()):
                return None
            if receipt.get("status") not in ("passed", "failed"):
                return None
            if receipt.get("run_status") not in ("succeeded", "partial"):
                return None
            for key, maximum in (("model_calls", 4), ("tool_calls", 12)):
                if type(receipt.get(key)) is not int or not 1 <= receipt[key] <= maximum:
                    return None
            for key in ("run_id", "session_id"):
                if not isinstance(receipt.get(key), str) or not re.fullmatch(
                    r"[A-Za-z0-9_-]{1,128}", receipt[key]
                ):
                    return None
            times = []
            for key in ("started_at", "finished_at"):
                if not isinstance(receipt.get(key), str) or len(receipt[key]) > 64:
                    return None
                parsed = datetime.fromisoformat(receipt[key])
                if parsed.tzinfo is None:
                    return None
                times.append(parsed)
            if times[1] < times[0]:
                return None
            checks = receipt.get("checks")
            if (
                not isinstance(checks, dict)
                or set(checks) != set(DAG_ACCEPTANCE_CHECKS)
                or any(type(checks[key]) is not bool for key in DAG_ACCEPTANCE_CHECKS)
            ):
                return None
            audit = receipt.get("audit")
            if (
                not isinstance(audit, dict)
                or audit.get("method") not in ("llm_and_rules", "rules_fallback")
                or audit.get("verdict") not in ("valid", "invalid")
                or not isinstance(audit.get("reason"), str)
            ):
                return None
            full_audit = audit["method"] == "llm_and_rules" and audit["verdict"] == "valid"
            if checks["answer_audit"] and not full_audit:
                return None
            if receipt["status"] == "passed":
                if not all(checks.values()) or not full_audit:
                    return None
            elif (
                all(checks.values())
                or not checks["live_run"]
                or receipt["model_calls"] == 0
                or receipt["tool_calls"] == 0
            ):
                return None
            usage = receipt.get("token_usage")
            token_keys = ("input_tokens", "output_tokens", "total_tokens")
            if not isinstance(usage, dict) or any(
                type(usage.get(key)) is not int or usage[key] < 0 for key in token_keys
            ):
                return None
            if usage["total_tokens"] != usage["input_tokens"] + usage["output_tokens"]:
                return None
            return {
                **expected,
                "status": receipt["status"],
                **{
                    key: receipt[key]
                    for key in (
                        "started_at",
                        "finished_at",
                        "run_id",
                        "session_id",
                        "run_status",
                        "model_calls",
                        "tool_calls",
                    )
                },
                "token_usage": {key: usage[key] for key in token_keys},
                "audit": {key: audit[key] for key in ("method", "verdict")},
                "checks": {key: checks[key] for key in DAG_ACCEPTANCE_CHECKS},
            }
        except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
            return None

    def dag_acceptance(self) -> dict | None:
        receipt = self._dag_acceptance_receipt()
        return receipt if receipt and receipt["status"] == "passed" else None

    def dag_acceptance_attempt(self) -> dict | None:
        receipt = self._dag_acceptance_receipt()
        return receipt if receipt and receipt["status"] == "failed" else None

    def model_connection(self) -> tuple[str, str, str]:
        name, base_url, env_key = self.model_name, self.model_base_url, self.model_api_key_env
        if self.codex_config is not None:
            with self.codex_config.open("rb") as source:
                document = tomllib.load(source)
            provider = document["model_providers"][document["model_provider"]]
            if provider.get("wire_api") != "responses":
                raise ValueError("Only Responses protocol is supported")
            name, base_url, env_key = document["model"], provider["base_url"], provider["env_key"]
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", env_key):
            raise ValueError("Invalid credential environment reference")
        key = (
            self.openai_api_key.get_secret_value()
            if env_key == "OPENAI_API_KEY"
            else os.environ.get(env_key, "")
        )
        parsed = urlsplit(base_url)
        if (
            not name.strip()
            or not key
            or parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Missing model/credential or unsafe endpoint")
        return name, base_url, key

    @property
    def market(self) -> str:
        return (
            {
                "shop": "SHOP_US",
                "jd": "JD_CN",
                "ebay": "EBAY_US",
                "bestbuy": "BESTBUY_US",
                "pdd": "PDD_CN",
                "taobao": "TAOBAO_CN",
            }[self.live_source]
            if self.data_mode == "live"
            else "EBAY_US"
        )

    def integrations(self) -> list[dict]:
        names = {
            "shop": "Shop official catalog",
            "ebay": f"eBay Browse · {self.ebay_environment}",
            "jd": "JD Union · Experimental",
            "bestbuy": "Best Buy Developer API",
            "pdd": "Pinduoduo affiliate (DDK) · Experimental",
            "taobao": "Taobao affiliate (Union) · Experimental",
        }
        markets = {
            "shop": "SHOP_US",
            "ebay": "EBAY_US",
            "jd": "JD_CN",
            "bestbuy": "BESTBUY_US",
            "pdd": "PDD_CN",
            "taobao": "TAOBAO_CN",
        }
        cny_sources = {"jd", "pdd", "taobao"}
        sources = []
        receipt = self.acceptance()
        for source, name in names.items():
            configured = self.model_copy(update={"data_mode": "live", "live_source": source})
            reasons = configured.data_blockers()
            sources.append(
                {
                    "source": source,
                    "name": name,
                    "market": markets[source],
                    "currency": "CNY" if source in cny_sources else "USD",
                    "role": "product",
                    "status": "blocked" if reasons else "configured",
                    "blockers": reasons,
                    "verification": "passed" if source == "shop" and receipt else "not_verified",
                }
            )
        reasons = self.experience_blockers()
        sources.append(
            {
                "source": "xiaohongshu",
                "name": "Xiaohongshu MCP · Public experiences",
                "market": None,
                "currency": None,
                "role": "experience",
                "status": "blocked" if reasons else "configured",
                "blockers": reasons,
                "verification": "not_verified",
            }
        )
        return sources

    def public(self) -> dict:
        dag_receipt = self._dag_acceptance_receipt()
        dag_passed = dag_receipt if dag_receipt and dag_receipt["status"] == "passed" else None
        dag_attempt = dag_receipt if dag_receipt and dag_receipt["status"] == "failed" else None
        return {
            "data_mode": self.data_mode,
            "model_mode": self.model_mode,
            "agent_engine": self.agent_engine,
            "auth_required": self.require_auth,
            "demo_scenario": self.demo_scenario if self.data_mode == "demo" else None,
            "source": "synthetic_catalog"
            if self.data_mode == "demo"
            else {
                "shop": "shop_catalog",
                "ebay": "ebay_browse",
                "jd": "jd_union",
                "bestbuy": "bestbuy_products",
                "pdd": "pdd_ddk",
                "taobao": "taobao_tbk",
            }[self.live_source],
            "ebay_environment": self.ebay_environment
            if self.data_mode == "live" and self.live_source == "ebay"
            else None,
            "markets": (
                [{"market": "EBAY_US", "currency": "USD"}]
                if self.data_mode == "demo"
                else [
                    {"market": item["market"], "currency": item["currency"]}
                    for item in sorted(
                        self.integrations(), key=lambda item: item["market"] != self.market
                    )
                    if item["role"] == "product"
                ]
            ),
            "blockers": self.blockers(),
            "model_blockers": self.model_blockers(),
            "integrations": self.integrations(),
            "last_acceptance": self.acceptance(),
            "dag_acceptance": dag_passed,
            "dag_acceptance_attempt": dag_attempt,
            "live_data_verification": "not_verified",
            "live_model_verification": "not_verified",
            "pipeline": (
                "Validated DAG → bounded concurrent execution → Reviewer → local replanning "
                "→ answer audit; "
                "reuse is constrained by scope and validity"
                if self.agent_engine == "dag"
                else "Legacy action loop: no DAG or incremental reuse"
                if self.model_mode == "live"
                else "Fixed rule-based workflow; changed requirements trigger a full rerun "
                "without cache reuse"
            ),
            "max_model_calls": self.max_model_calls,
            "max_tool_calls": self.max_tool_calls,
            "max_reviews": self.max_reviews,
            "max_replans": self.max_replans,
            "max_concurrency": self.max_concurrency,
            "live_cache_enabled": self.allow_live_cache,
            "dag_live_verification": "passed"
            if dag_passed
            else "incomplete"
            if dag_attempt
            else "not_verified",
            "capabilities": ["search", "details", "evidence", "deterministic_comparison"]
            + (
                ["dag", "refs", "local_replanning", "scoped_reuse", "preferences"]
                if self.agent_engine == "dag"
                else []
            ),
        }
