import os

import httpx
import pytest

from worthpilot.adapters import EbayAdapter
from worthpilot.agent import request_action
from worthpilot.config import Settings

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("WP_RUN_LIVE_TESTS") != "1", reason="真实接口未授权启用；默认不联网、不付费"
    ),
]


async def test_live_ebay_explicit_opt_in(shopping_request):
    settings = Settings()
    if settings.data_mode != "live" or settings.live_source != "ebay" or settings.blockers():
        pytest.skip("blocked: 需要 live 数据模式、token、权限与保存确认及显式调用许可")
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = EbayAdapter(settings, client)
        identifiers = await adapter.search(shopping_request)
        assert identifiers, "真实接口未检索到候选，不能验证详情读取"
        candidate = await adapter.details(identifiers[0])
        assert candidate.offer.source == "ebay_browse"


async def test_live_model_explicit_opt_in(shopping_request):
    settings = Settings()
    if settings.model_mode != "live" or settings.blockers():
        pytest.skip("blocked: 需要 live 模型模式、名称、凭证与显式付费调用许可")
    action, receipt = await request_action(
        settings,
        {
            "request": shopping_request.model_dump(mode="json"),
            "turn": 1,
            "turns_remaining_including_this": 4,
            "search_count": 0,
            "search_results": [],
        },
    )
    assert action.action == "search"
    assert receipt["total_tokens"] is not None
