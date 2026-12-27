import asyncio
import html
import ipaddress
import json
import re
import unicodedata
from datetime import UTC, datetime
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from worthpilot.adapters import SourceError, check_json_depth

PROTOCOL = "2025-06-18"
UPSTREAM_REVISION = "7f0fe84a319b66d4226d9a71373406b663ffe67c"
READ_TOOLS = frozenset({"check_login_status", "search_feeds", "get_feed_detail"})
NOTE_ID = re.compile(r"[a-f0-9]{24}")


class XhsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    enabled: bool = False
    mcp_url: str | None = Field(default=None, repr=False)
    access_approved: bool = False
    storage_approved: bool = False
    auth_token: SecretStr = Field(default_factory=lambda: SecretStr(""), exclude=True)
    timeout_seconds: float = Field(default=15, ge=1, le=60)
    operation_timeout_seconds: float = Field(default=60, ge=1, le=120)
    max_http_requests: int = Field(default=12, ge=1, le=24)
    max_notes: int = Field(default=2, ge=1, le=2)
    max_response_bytes: int = Field(default=512_000, ge=1024, le=1_000_000)
    max_excerpt_chars: int = Field(default=240, ge=80, le=400)

    @field_validator("mcp_url")
    @classmethod
    def validate_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        try:
            parsed = urlsplit(value)
            host = parsed.hostname or ""
            local = host == "localhost"
            try:
                local = local or ipaddress.ip_address(host).is_loopback
            except ValueError:
                pass
            if (
                len(value) > 2048
                or not host
                or parsed.scheme not in {"https", "http"}
                or (parsed.scheme == "http" and not local)
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or not parsed.path.rstrip("/").endswith("/mcp")
                or parsed.port == 0
                or re.search(r"[\s\\\x00-\x1f]", value)
            ):
                raise ValueError
        except ValueError:
            raise ValueError(
                "MCP URL must explicitly use /mcp; HTTP is allowed only for loopback addresses, "
                "without credentials or query strings"
            ) from None
        return value

    @field_validator("auth_token")
    @classmethod
    def validate_auth_token(cls, value: SecretStr) -> SecretStr:
        token = value.get_secret_value()
        if len(token) > 4096 or any(
            ord(character) < 33 or ord(character) > 126 for character in token
        ):
            raise ValueError("MCP service token must be an ASCII string without whitespace")
        return value


class PublicNoteEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_id: str
    note_id: str = Field(pattern=r"^[a-f0-9]{24}$")
    source_kind: Literal["xiaohongshu_public_note"] = "xiaohongshu_public_note"
    evidence_kind: Literal["subjective_experience"] = "subjective_experience"
    trust: Literal["unverified_author_claim"] = "unverified_author_claim"
    content_is_untrusted: Literal[True] = True
    usable_for_constraints: Literal[False] = False
    product_identity_verified: Literal[False] = False
    match_basis: Literal["explicit_terms_only"] = "explicit_terms_only"
    matched_terms: tuple[str, ...]
    title: str = Field(max_length=120)
    excerpt: str = Field(max_length=400)
    source_url: str
    observed_at: datetime
    source_fields: tuple[Literal["data.note.title", "data.note.desc"], ...] = (
        "data.note.title",
        "data.note.desc",
    )
    mentioned_topics: tuple[str, ...] = ()


def _json_document(raw: str | bytes) -> dict:
    try:
        result = json.loads(raw)
        check_json_depth(result)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (ValueError, RecursionError, UnicodeError):
        raise SourceError(
            "parse_error", "Xiaohongshu MCP returned an incompatible data structure"
        ) from None


def _normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _approved_terms(values: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    if (
        not isinstance(values, (list, tuple))
        or not 1 <= len(values) <= 6
        or any(not isinstance(term, str) or not 2 <= len(term.strip()) <= 80 for term in values)
    ):
        raise SourceError(
            "invalid_arguments",
            "Caller-confirmed brand and exact-model matching terms are required",
        )
    terms = tuple(dict.fromkeys(term.strip() for term in values))
    if not any(
        re.search(r"\d", term) and not re.fullmatch(r"[\d\s.,]+(?:[GgTt][Bb]|元|美元)?", term)
        for term in terms
    ):
        raise SourceError(
            "invalid_arguments",
            "Matching terms must include an exact model or generation number; "
            "a brand alone cannot identify a product",
        )
    if any(re.search(r"https?://|[\x00-\x1f]", term) for term in terms):
        raise SourceError(
            "invalid_arguments", "Matching terms must not contain URLs or control characters"
        )
    return terms


def _matches(text: str, terms: tuple[str, ...]) -> bool:
    normalized = _normalized(text)
    return all(
        re.search(r"(?<![a-z0-9])" + re.escape(_normalized(term)) + r"(?![a-z0-9])", normalized)
        for term in terms
    )


def _matches_any(text: str, terms: tuple[str, ...]) -> bool:
    normalized = _normalized(text)
    return any(
        re.search(r"(?<![a-z0-9])" + re.escape(_normalized(term)) + r"(?![a-z0-9])", normalized)
        for term in terms
    )


def _research_terms(values: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Research mode accepts only the bounded category/use-case vocabulary."""
    from worthpilot.intake import lexicon

    if (
        not isinstance(values, (list, tuple))
        or not 1 <= len(values) <= 6
        or any(not isinstance(term, str) or not 2 <= len(term.strip()) <= 80 for term in values)
    ):
        raise SourceError(
            "invalid_arguments",
            "Research terms must be 1 to 6 category or use-case terms from the approved list",
        )
    allowed = {_normalized(term) for term in lexicon()["research_match_terms"]}
    terms = tuple(dict.fromkeys(term.strip() for term in values))
    if any(_normalized(term) not in allowed for term in terms):
        raise SourceError(
            "invalid_arguments",
            "Research terms must come from the bounded category and use-case vocabulary",
        )
    return terms


def _redacted_text(value: str, secrets: tuple[str, ...], limit: int) -> str:
    text = html.unescape(value[:20_000])
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[token removed]")
    text = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"(?i)(?:https?://|www\.)\S+", "[external link removed]", text)
    text = re.sub(
        r"(?i)\b(?:xsec[_-]?token|cookie|authorization|password|access[_-]?token)\b"
        r"\s*[:=]\s*[^\n]+",
        "[sensitive field removed]",
        text,
    )
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", "[email removed]", text)
    text = re.sub(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)", "[phone removed]", text)
    text = "".join(
        character
        for character in text
        if not unicodedata.category(character).startswith("C") or character in "\n\t"
    )
    return " ".join(text.split())[:limit]


class XiaohongshuAdapter:
    def __init__(self, config: XhsConfig, client: httpx.AsyncClient):
        self.config = config
        self.client = client
        self.http_attempts = 0
        self._request_id = 0
        self._session_id: str | None = None
        self._initialized = False
        self._logged_in = False
        self._login_checked = False
        self._last_error: str | None = None
        self._references: dict[str, tuple[SecretStr, float, tuple[str, ...]]] = {}
        self._lock = asyncio.Lock()

    def health(self) -> dict:
        blocker = self._configuration_blocker()
        return {
            "status": "blocked"
            if blocker or self._last_error
            else ("ready" if self._logged_in else "configured_not_verified"),
            "reason": blocker or self._last_error,
            "login_status": "logged_in"
            if self._logged_in
            else ("not_logged_in" if self._login_checked else "not_checked"),
            "network_probe": self._login_checked,
            "http_attempts": self.http_attempts,
            "source_kind": "xiaohongshu_public_note",
            "usable_for_constraints": False,
            "max_notes": self.config.max_notes,
        }

    def clear(self) -> None:
        self._references.clear()
        self._session_id = None
        self._initialized = False
        self._logged_in = False
        self._login_checked = False

    def _configuration_blocker(self) -> str | None:
        if not self.config.enabled or not self.config.mcp_url:
            return "not_configured"
        if not self.config.access_approved:
            return "access_not_approved"
        if not self.config.storage_approved:
            return "storage_not_approved"
        return None

    async def _post(self, method: str, params: dict, *, notification: bool = False) -> dict:
        blocker = self._configuration_blocker()
        if blocker:
            raise SourceError(
                blocker,
                "Xiaohongshu supplement source is disabled, unconfigured "
                "or missing confirmed access permission",
            )
        if self.http_attempts >= self.config.max_http_requests:
            raise SourceError("budget_exhausted", "Xiaohongshu MCP HTTP request budget exhausted")
        self.http_attempts += 1
        self._request_id += 1
        request_id = self._request_id
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            payload["id"] = request_id
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": "WorthPilot/0.2 (read-only public-note research)",
        }
        if method != "initialize":
            headers["MCP-Protocol-Version"] = PROTOCOL
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        request = self.client.build_request(
            "POST",
            self.config.mcp_url,
            headers=headers,
            json=payload,
            timeout=self.config.timeout_seconds,
        )
        allowed_headers = {key.lower() for key in headers} | {"host", "content-length"}
        for key in tuple(request.headers):
            if key not in allowed_headers:
                request.headers.pop(key)
        if self.config.auth_token.get_secret_value():
            request.headers["Authorization"] = "Bearer " + self.config.auth_token.get_secret_value()
        response = None
        try:
            async with asyncio.timeout(self.config.timeout_seconds):
                response = await self.client.send(
                    request,
                    stream=True,
                    follow_redirects=False,
                    auth=None,
                )
                if response.status_code in {401, 403}:
                    raise SourceError(
                        "authorization_denied",
                        "Xiaohongshu MCP denied access; check service authorization",
                    )
                if response.status_code == 429:
                    raise SourceError(
                        "rate_limited",
                        "Xiaohongshu MCP rate limit reached; stopped without automatic retry",
                    )
                if response.is_redirect:
                    raise SourceError("redirect_blocked", "Xiaohongshu MCP redirect was blocked")
                if not response.is_success:
                    raise SourceError(
                        "unavailable", "Xiaohongshu MCP request failed; no substitute data was used"
                    )
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise SourceError(
                        "protocol_error",
                        "Xiaohongshu MCP returned an unnegotiated compressed response",
                    )
                length = response.headers.get("content-length", "")
                if length.isdigit() and int(length) > self.config.max_response_bytes:
                    raise SourceError(
                        "response_too_large", "Xiaohongshu MCP response exceeds the size limit"
                    )
                if method == "initialize":
                    session_id = response.headers.get("mcp-session-id")
                    if session_id is not None and not re.fullmatch(
                        r"[\x21-\x7e]{1,200}",
                        session_id,
                    ):
                        raise SourceError(
                            "protocol_error", "Xiaohongshu MCP session identifier is incompatible"
                        )
                    self._session_id = session_id
                if notification:
                    if response.status_code not in {202, 204}:
                        raise SourceError(
                            "protocol_error",
                            "Xiaohongshu MCP initialization notification was not acknowledged",
                        )
                    return {}
                result = await self._read_response(response, request_id)
                if "error" in result:
                    raise SourceError(
                        "remote_error",
                        "Xiaohongshu MCP returned a protocol error; the raw error is hidden",
                    )
                if not isinstance(result.get("result"), dict):
                    raise SourceError(
                        "protocol_error", "Xiaohongshu MCP response is missing the tool result"
                    )
                return result["result"]
        except (TimeoutError, httpx.TimeoutException):
            raise SourceError(
                "timeout", "Xiaohongshu MCP timed out; stopped without automatic retry"
            ) from None
        except httpx.HTTPError:
            raise SourceError(
                "unavailable", "The configured Xiaohongshu MCP service is unreachable"
            ) from None
        finally:
            if response is not None:
                await response.aclose()

    async def _read_response(self, response: httpx.Response, request_id: int) -> dict:
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
        if content_type not in {"application/json", "text/event-stream"}:
            raise SourceError("protocol_error", "Xiaohongshu MCP response type is incompatible")
        buffer = bytearray()
        received = 0
        async for chunk in response.aiter_bytes():
            received += len(chunk)
            if received > self.config.max_response_bytes:
                raise SourceError(
                    "response_too_large", "Xiaohongshu MCP response exceeds the size limit"
                )
            buffer.extend(chunk)
            if content_type == "text/event-stream":
                while separator := re.search(rb"\r?\n\r?\n", buffer):
                    frame = bytes(buffer[: separator.start()])
                    del buffer[: separator.end()]
                    data = b"\n".join(
                        line[5:].lstrip(b" ")
                        for line in frame.splitlines()
                        if line.startswith(b"data:")
                    )
                    if data:
                        document = _json_document(data)
                        if "method" in document and "id" not in document:
                            continue
                        return self._validate_rpc(document, request_id)
        if content_type == "text/event-stream":
            raise SourceError("protocol_error", "Xiaohongshu MCP stream returned no result")
        return self._validate_rpc(_json_document(bytes(buffer)), request_id)

    def _validate_rpc(self, document: dict, request_id: int) -> dict:
        if (
            document.get("jsonrpc") != "2.0"
            or type(document.get("id")) is not int
            or document["id"] != request_id
            or "method" in document
        ):
            raise SourceError(
                "protocol_error", "Xiaohongshu MCP response does not match the current request"
            )
        return document

    async def _initialize(self) -> None:
        if self._initialized:
            return
        result = await self._post(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "worthpilot-xhs-readonly", "version": "0.2.0"},
            },
        )
        if result.get("protocolVersion") != PROTOCOL:
            raise SourceError("protocol_error", "Xiaohongshu MCP protocol version does not match")
        capabilities = result.get("capabilities")
        if not isinstance(capabilities, dict) or "tools" not in capabilities:
            raise SourceError("protocol_error", "Xiaohongshu MCP did not declare tool capabilities")
        await self._post("notifications/initialized", {}, notification=True)
        listed = await self._post("tools/list", {})
        tools = listed.get("tools")
        if not isinstance(tools, list) or len(tools) > 128 or listed.get("nextCursor"):
            raise SourceError(
                "protocol_error",
                "Xiaohongshu MCP tool catalog is incompatible or exceeds the single-page limit",
            )
        schemas = {
            tool.get("name"): tool.get("inputSchema")
            for tool in tools
            if isinstance(tool, dict) and isinstance(tool.get("name"), str)
        }
        for name, arguments in {
            "check_login_status": {},
            "search_feeds": {"keyword": "string"},
            "get_feed_detail": {
                "feed_id": "string",
                "xsec_token": "string",
                "load_all_comments": "boolean",
            },
        }.items():
            schema = schemas.get(name)
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise SourceError(
                    "protocol_error", "Xiaohongshu MCP is missing a verified read-only tool"
                )
            properties = schema.get("properties", {})
            if not isinstance(properties, dict) or any(
                not isinstance(properties.get(key), dict) or properties[key].get("type") != kind
                for key, kind in arguments.items()
            ):
                raise SourceError(
                    "protocol_error",
                    "Xiaohongshu MCP read-only tool argument contract is incompatible",
                )
        self._initialized = True

    async def _tool(self, name: str, arguments: dict) -> str:
        if name not in READ_TOOLS:
            raise SourceError(
                "forbidden_tool",
                "Only login-status checks and read-only public-note queries are allowed",
            )
        result = await self._post("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            self._logged_in = False
            raise SourceError(
                "source_error",
                "Xiaohongshu read-only tool failed; manually check login or access restrictions",
            )
        content = result.get("content")
        if (
            not isinstance(content, list)
            or len(content) != 1
            or not isinstance(content[0], dict)
            or content[0].get("type") != "text"
            or not isinstance(content[0].get("text"), str)
        ):
            raise SourceError("parse_error", "Xiaohongshu MCP text result is incompatible")
        return content[0]["text"]

    async def _check_login(self) -> bool:
        self._logged_in = False
        self._login_checked = False
        await self._initialize()
        text = await self._tool("check_login_status", {})
        self._login_checked = True
        if text.startswith("✅ 已登录\n"):
            self._logged_in = True
            return True
        if text.startswith("❌ 未登录\n"):
            self._last_error = "login_required"
            return False
        raise SourceError(
            "protocol_error",
            "Xiaohongshu MCP login-status format is unknown; login cannot be assumed",
        )

    async def _run_operation(self, operation):
        if self._lock.locked():
            raise SourceError(
                "busy", "Concurrent operations on the same Xiaohongshu adapter are not supported"
            )
        async with self._lock:
            try:
                async with asyncio.timeout(self.config.operation_timeout_seconds):
                    result = await operation()
                    if self._logged_in:
                        self._last_error = None
                    return result
            except TimeoutError:
                self._references.clear()
                self._last_error = "timeout"
                raise SourceError(
                    "timeout", "Xiaohongshu experience supplement reached the overall timeout"
                ) from None
            except SourceError as error:
                self._references.clear()
                self._last_error = error.code
                raise
            except asyncio.CancelledError:
                self._references.clear()
                raise

    async def check_login_status(self) -> bool:
        return await self._run_operation(self._check_login)

    async def _require_login(self) -> None:
        if not await self._check_login():
            raise SourceError(
                "login_required",
                "Xiaohongshu MCP is not logged in; "
                "this app will not scan QR codes or read other projects' credentials",
            )

    async def _search(
        self, query: str, terms: tuple[str, ...], *, any_term: bool = False
    ) -> list[str]:
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 120:
            raise SourceError(
                "invalid_arguments", "Public-note search terms must be between 2 and 120 characters"
            )
        if re.search(r"[\x00-\x1f]", query):
            raise SourceError(
                "invalid_arguments", "Public-note search terms must not contain control characters"
            )
        self._references.clear()
        document = _json_document(await self._tool("search_feeds", {"keyword": query.strip()}))
        feeds = document.get("feeds")
        if not isinstance(feeds, list) or len(feeds) > 100:
            raise SourceError(
                "parse_error", "Xiaohongshu MCP search results are missing a bounded note list"
            )
        for feed in feeds:
            if not isinstance(feed, dict) or feed.get("modelType") != "note":
                continue
            note_id, token, card = feed.get("id"), feed.get("xsecToken"), feed.get("noteCard")
            if (
                not isinstance(note_id, str)
                or not NOTE_ID.fullmatch(note_id)
                or not isinstance(token, str)
                or not re.fullmatch(r"[A-Za-z0-9_+/=-]{1,2048}", token)
                or not isinstance(card, dict)
                or not isinstance(card.get("displayTitle"), str)
            ):
                continue
            title = _redacted_text(card["displayTitle"], (token,), 120)
            matched = _matches_any(title, terms) if any_term else _matches(title, terms)
            if not matched:
                continue
            self._references[note_id] = (SecretStr(token), monotonic(), terms)
            if len(self._references) >= self.config.max_notes:
                break
        return list(self._references)

    async def search_notes(
        self,
        query: str,
        approved_terms: list[str] | tuple[str, ...],
    ) -> list[str]:
        terms = _approved_terms(approved_terms)

        async def operation():
            await self._require_login()
            return await self._search(query, terms)

        return await self._run_operation(operation)

    async def _detail(
        self, note_id: str, terms: tuple[str, ...], *, any_term: bool = False
    ) -> PublicNoteEvidence | None:
        reference = self._references.pop(note_id, None)
        if reference is None or monotonic() - reference[1] > 120 or reference[2] != terms:
            raise SourceError(
                "invalid_arguments",
                "Only notes from this search with matching terms can be read; "
                "the reference may have expired",
            )
        token = reference[0].get_secret_value()
        document = _json_document(
            await self._tool(
                "get_feed_detail",
                {
                    "feed_id": note_id,
                    "xsec_token": token,
                    "load_all_comments": False,
                },
            )
        )
        data = document.get("data")
        note = data.get("note") if isinstance(data, dict) else None
        if (
            document.get("feed_id") != note_id
            or not isinstance(note, dict)
            or note.get("noteId") != note_id
            or not isinstance(note.get("title"), str)
            or not isinstance(note.get("desc"), str)
        ):
            raise SourceError(
                "parse_error", "Xiaohongshu MCP detail identity or body does not match"
            )
        detail_token = note.get("xsecToken")
        secrets = (
            token,
            self.config.auth_token.get_secret_value(),
            self._session_id or "",
            detail_token if isinstance(detail_token, str) else "",
        )
        title = _redacted_text(note["title"], secrets, 120)
        description = _redacted_text(note["desc"], secrets, 20_000)
        excerpt = description[: min(self.config.max_excerpt_chars, len(description) // 2)]
        text = title + "\n" + excerpt
        if any_term:
            if not excerpt or not _matches_any(text, terms):
                return None
            matched = tuple(term for term in terms if _matches_any(text, (term,)))
        else:
            if not excerpt or not _matches(text, terms):
                return None
            matched = terms
        topics = tuple(
            term for term in ("续航", "发热", "噪音", "售后", "卡顿", "故障") if term in text
        )
        return PublicNoteEvidence(
            evidence_id="xhs-note-" + note_id,
            note_id=note_id,
            matched_terms=matched,
            title=title,
            excerpt=excerpt,
            source_url="https://www.xiaohongshu.com/explore/" + note_id,
            observed_at=datetime.now(UTC),
            mentioned_topics=topics,
        )

    async def get_note_detail(
        self,
        note_id: str,
        approved_terms: list[str] | tuple[str, ...],
    ) -> PublicNoteEvidence | None:
        terms = _approved_terms(approved_terms)
        if not isinstance(note_id, str) or not NOTE_ID.fullmatch(note_id):
            raise SourceError("invalid_arguments", "Note ID format is invalid")
        if note_id not in self._references:
            raise SourceError(
                "invalid_arguments", "Note is not in the search results authorized for this read"
            )

        async def operation():
            await self._require_login()
            return await self._detail(note_id, terms)

        return await self._run_operation(operation)

    async def collect(
        self,
        query: str,
        approved_terms: list[str] | tuple[str, ...],
    ) -> list[PublicNoteEvidence]:
        terms = _approved_terms(approved_terms)

        async def operation():
            try:
                await self._require_login()
                identifiers = await self._search(query, terms)
                evidence = []
                for note_id in identifiers:
                    note = await self._detail(note_id, terms)
                    if note is not None:
                        evidence.append(note)
                return evidence
            finally:
                self._references.clear()

        return await self._run_operation(operation)

    async def research(
        self,
        query: str,
        approved_terms: list[str] | tuple[str, ...],
    ) -> list[PublicNoteEvidence]:
        """Search public notes by category/use-case terms (no known model required).

        Uses the same read-only tools and login check as :meth:`collect`. Matching is
        any-term over the bounded research vocabulary; every returned note still needs a
        real post link and a detail body that matches at least one approved term.
        """
        terms = _research_terms(approved_terms)

        async def operation():
            try:
                await self._require_login()
                identifiers = await self._search(query, terms, any_term=True)
                evidence = []
                for note_id in identifiers:
                    note = await self._detail(note_id, terms, any_term=True)
                    if note is not None:
                        evidence.append(note)
                return evidence
            finally:
                self._references.clear()

        return await self._run_operation(operation)
