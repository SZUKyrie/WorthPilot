import httpx
import pytest

from tests.conftest import submit_run
from tests.test_shop import product
from worthpilot.adapters import SourceError
from worthpilot.domain import utcnow
from worthpilot.pipeline import execute_run
from worthpilot.shop import ShopAdapter
from worthpilot.xiaohongshu import PublicNoteEvidence, XiaohongshuAdapter


def prepare(settings, shopping_request, monkeypatch, *, configured=False, maximum=12):
    settings = settings.model_copy(
        update={
            "data_mode": "live",
            "live_source": "shop",
            "allow_shop_calls": True,
            "allow_xhs_calls": configured,
            "xhs_access_approved": configured,
            "xhs_storage_approved": configured,
            "xhs_mcp_url": "http://127.0.0.1:18060/mcp",
            "max_tool_calls": maximum,
        }
    )
    request = shopping_request.model_copy(
        update={
            "market": "SHOP_US",
            "include_experiences": True,
            "experience_terms": ["ThinkBook 14 G6"],
        }
    )

    async def catalog(_adapter, name, _catalog):
        return {"products": [product()]} if name == "search_catalog" else {"product": product()}

    monkeypatch.setattr(ShopAdapter, "call", catalog)
    return settings, request


async def test_unconfigured_feedback_is_explicit_not_fake(
    repository, settings, shopping_request, monkeypatch
):
    settings, request = prepare(settings, shopping_request, monkeypatch)
    created = submit_run(repository, settings, request)
    await execute_run(repository, settings, repository.claim())
    run = repository.run(created["id"])
    assert run["status"] == "partial" and run["model_calls"] == 0 and run["tool_calls"] == 2
    assert run["report"]["experience_status"] == "blocked"
    assert not run["report"]["experience_notes"] and run["report"]["recommended_ids"]


async def test_experience_terms_require_clarification(
    repository, settings, shopping_request, monkeypatch
):
    settings, request = prepare(settings, shopping_request, monkeypatch)
    request = request.model_copy(update={"experience_terms": []})
    created = submit_run(repository, settings, request)
    assert created["status"] == "waiting_for_input" and repository.claim() is None


@pytest.mark.parametrize("maximum,expected_status,calls", [(12, "collected", 4), (3, "failed", 3)])
async def test_feedback_http_counts_share_budget_and_never_supply_specs(
    repository,
    settings,
    shopping_request,
    monkeypatch,
    maximum,
    expected_status,
    calls,
):
    settings, request = prepare(
        settings, shopping_request, monkeypatch, configured=True, maximum=maximum
    )
    original = httpx.AsyncClient

    class OfflineClient(original):
        def __init__(self, **kwargs):
            super().__init__(
                **kwargs,
                transport=httpx.MockTransport(
                    lambda _request: httpx.Response(200, json={"offline_test": True})
                ),
            )

    async def collect(adapter, query, approved_terms):
        assert "ThinkBook 14 G6" in query and approved_terms == ["ThinkBook 14 G6"]
        for _attempt in range(2):
            await adapter.client.post(adapter.config.mcp_url, json={"offline_contract": True})
        return [
            PublicNoteEvidence(
                evidence_id="xhs-note-" + "a" * 24,
                note_id="a" * 24,
                matched_terms=("ThinkBook 14 G6",),
                title="离线合同笔记 ThinkBook 14 G6",
                excerpt="离线构造：ThinkBook 14 G6 使用体验，发热是作者主观说法，不是规格。",
                source_url="https://www.xiaohongshu.com/explore/" + "a" * 24,
                observed_at=utcnow(),
                mentioned_topics=("发热",),
            )
        ]

    monkeypatch.setattr(httpx, "AsyncClient", OfflineClient)
    monkeypatch.setattr(XiaohongshuAdapter, "collect", collect)
    created = submit_run(repository, settings, request)
    await execute_run(repository, settings, repository.claim())
    run = repository.run(created["id"])
    assert run["report"], run["error"]
    assert run["tool_calls"] == calls
    assert run["report"]["experience_status"] == expected_status
    assert run["report"]["comparisons"][0]["candidate"]["ram_gb"] == 16
    assert len(repository.evidence(run["id"])) == 1
    if expected_status == "collected":
        note = run["report"]["experience_notes"][0]
        assert (
            note["usable_for_constraints"] is False and note["product_identity_verified"] is False
        )
    else:
        assert not run["report"]["experience_notes"] and run["status"] == "partial"


async def test_login_failure_keeps_price_report(
    repository, settings, shopping_request, monkeypatch
):
    settings, request = prepare(settings, shopping_request, monkeypatch, configured=True)

    async def blocked(*_arguments):
        raise SourceError("login_required", "未登录；不得生成笔记")

    monkeypatch.setattr(XiaohongshuAdapter, "collect", blocked)
    created = submit_run(repository, settings, request)
    await execute_run(repository, settings, repository.claim())
    run = repository.run(created["id"])
    assert run["status"] == "partial" and run["report"]["experience_status"] == "blocked"
    assert run["report"]["recommended_ids"] and run["tool_calls"] == 2
