import json

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from worthpilot.api import create_app
from worthpilot.domain import ShoppingRequest


@pytest.mark.parametrize(
    "market,currency", [("JD_CN", "USD"), ("SHOP_US", "CNY"), ("EBAY_US", "CNY")]
)
def test_cross_market_currency_rejected(market, currency):
    with pytest.raises(ValidationError, match="currency"):
        ShoppingRequest(purpose="测试", market=market, currency=currency)


def test_jd_cny_is_explicit_and_not_auto_converted(shopping_request):
    request = ShoppingRequest.model_validate(
        {
            **shopping_request.model_dump(),
            "market": "JD_CN",
            "currency": "CNY",
            "budget": "5000",
        }
    )
    assert request.currency == "CNY" and request.budget == 5000


def test_submit_checks_selected_source_not_default(settings, repository, shopping_request):
    settings = settings.model_copy(
        update={
            "data_mode": "live",
            "live_source": "shop",
            "allow_shop_calls": True,
            "jd_app_key": SecretStr(""),
            "jd_app_secret": SecretStr(""),
            "ebay_access_token": SecretStr(""),
        }
    )
    with TestClient(create_app(settings, repository)) as client:
        capabilities = client.get("/api/v1/capabilities").json()
        assert capabilities["blockers"] == []
        assert {item["market"] for item in capabilities["markets"]} == {
            "SHOP_US",
            "EBAY_US",
            "JD_CN",
            "BESTBUY_US",
            "PDD_CN",
            "TAOBAO_CN",
        }
        states = {item["source"]: item for item in capabilities["integrations"]}
        assert states["shop"]["status"] == "configured"
        assert (
            states["jd"]["status"]
            == states["ebay"]["status"]
            == states["xiaohongshu"]["status"]
            == "blocked"
        )
        for market, currency in [("JD_CN", "CNY"), ("EBAY_US", "USD")]:
            session = client.post("/api/v1/sessions").json()
            result = client.post(
                f"/api/v1/sessions/{session['id']}/runs",
                headers={"Idempotency-Key": "source-test-" + market},
                json={
                    "expected_revision": 0,
                    "request": {
                        **shopping_request.model_dump(mode="json"),
                        "market": market,
                        "currency": currency,
                    },
                },
            ).json()
            assert (
                result["status"] == "blocked" and result["model_calls"] == result["tool_calls"] == 0
            )
            assert result["report"] is None


def test_source_status_does_not_reveal_credentials(settings):
    settings = settings.model_copy(
        update={
            "jd_app_key": SecretStr("private-jd-key"),
            "jd_app_secret": SecretStr("private-jd-secret"),
            "xhs_mcp_token": SecretStr("private-xhs-token"),
            "xhs_mcp_url": "http://127.0.0.1:18060/mcp",
        }
    )
    serialized = json.dumps(settings.public())
    assert "private-" not in serialized and "127.0.0.1:18060" not in serialized
