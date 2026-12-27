import ast
import re
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.conftest import submit_run
from tests.test_api import create_run
from worthpilot import domain
from worthpilot.adapters import DemoAdapter
from worthpilot.agent import INSTRUCTIONS
from worthpilot.categories import category_blockers
from worthpilot.dag_agent import AUDIT_PROMPT, PLANNER_PROMPT, REVIEW_PROMPT
from worthpilot.domain import ShoppingRequest
from worthpilot.persistence import EvidenceRecord, Run
from worthpilot.pipeline import execute_run


def assert_english_narrative(text):
    assert text
    assert not re.search(r"[\u3400-\u9fff，。；：！？、（）【】「」“”‘’]", text), text


@pytest.fixture(autouse=True)
def prohibit_network(monkeypatch):
    async def denied(*_arguments, **_options):
        pytest.fail("Localization tests must not make network calls")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", denied)


@pytest.mark.parametrize("engine", ["action_loop", "dag"])
@pytest.mark.parametrize(
    ("scenario", "budget_basis"), [("normal", "item"), ("normal", "total"), ("empty", "item")]
)
async def test_new_reports_and_events_use_english(
    repository, settings, shopping_request, engine, scenario, budget_basis
):
    configuration = settings.model_copy(update={"agent_engine": engine, "demo_scenario": scenario})
    request = shopping_request.model_copy(update={"budget_basis": budget_basis})
    created = submit_run(repository, configuration, request)
    await execute_run(repository, configuration, repository.claim())
    result = repository.run(created["id"])
    report = result["report"]
    assert result["status"] in {"succeeded", "partial"}
    assert report["request"] == request.model_dump(mode="json")
    assert report["request"]["category"] == "laptop"
    assert result["model_calls"] == 0
    assert result["tool_calls"] == (1 if scenario == "empty" else 7)
    for text in [report["summary"], report["ranking_explanation"], *report["limitations"]]:
        assert_english_narrative(text)
    if not report["recommended_ids"]:
        assert report["summary"] == (
            "No recommendation is ready to publish. Review failed constraints and unknowns. "
            "Requirements are never relaxed automatically."
        )
    assert (
        "Listed price is not the total cost; unknown shipping, tax and other fees are not zero."
        in report["limitations"]
    )
    for comparison in report["comparisons"]:
        for check in comparison["checks"]:
            assert_english_narrative(check["reason"])
            if check["field"] == "budget" and check["status"] == "unknown":
                assert check["reason"] == (
                    f"Known subtotal {comparison['known_subtotal']}; "
                    "costs are incomplete. Unknown does not mean zero."
                )
    for evidence in repository.evidence(created["id"]):
        assert evidence["summary"] == "Constructed demo data, not a real merchant offer"
        assert evidence["source_kind"] == "synthetic"
    for event in repository.events(created["id"]):
        assert_english_narrative(event["summary"])


async def test_source_text_and_historical_records_are_not_rewritten(
    app, repository, settings, shopping_request, monkeypatch
):
    original_details = DemoAdapter.details
    source_title = "商家原始标题：保持原文"
    source_excerpt = "卖家说明：内存和费用以原始资料为准。"

    async def source_details(adapter, item_id):
        candidate = await original_details(adapter, item_id)
        candidate.title = source_title
        candidate.source_excerpts = {"title": source_excerpt}
        return candidate

    monkeypatch.setattr(DemoAdapter, "details", source_details)
    created = submit_run(repository, settings, shopping_request)
    await execute_run(repository, settings, repository.claim())
    report = repository.run(created["id"])["report"]
    assert report["request"]["purpose"] == shopping_request.purpose
    for comparison in report["comparisons"]:
        assert comparison["candidate"]["title"] == source_title
        assert comparison["candidate"]["source_excerpts"] == {"title": source_excerpt}
    historical_report = {**report, "summary": "历史报告原文；不会自动翻译。"}
    evidence = repository.evidence(created["id"])[0]
    historical_evidence = {**evidence, "summary": "历史证据摘要；不会自动翻译。"}
    with repository.transaction() as database:
        database.get(Run, created["id"]).report = historical_report
        database.get(EvidenceRecord, evidence["evidence_id"]).payload = historical_evidence
    with TestClient(app) as client:
        assert client.get(f"/api/v1/runs/{created['id']}/report").json() == historical_report
        revised = create_run(
            client, shopping_request, created["session_id"], revision=1, key="localized-revision"
        ).json()
        await execute_run(repository, settings, repository.claim())
        new_report = client.get(f"/api/v1/runs/{revised['id']}/report").json()
        assert_english_narrative(new_report["summary"])
        assert client.get(f"/api/v1/runs/{created['id']}/report").json() == historical_report
        assert historical_evidence in client.get(f"/api/v1/runs/{created['id']}/evidence").json()


def test_clarifications_and_category_boundary_remain_explicit():
    request = ShoppingRequest(purpose="学习和编程", include_experiences=True)
    assert request.clarifications() == [
        "Please confirm the shopping market",
        "Please confirm the currency",
        "Please confirm the budget limit",
        "Please confirm the budget basis (listed price or total cost)",
        "Please provide brand and exact-model matching terms for Xiaohongshu search",
    ]
    assert request.purpose == "学习和编程"
    unsupported = ShoppingRequest(purpose="Shopping", category="phone")
    assert unsupported.category == "phone"
    assert category_blockers("phone") == [
        "Product category 'phone' is not supported yet; supported categories: laptop"
    ]
    with pytest.raises(ValidationError):
        ShoppingRequest(purpose="Shopping", category="Phone")


def test_api_errors_and_config_blockers_use_english(app, settings, shopping_request):
    with TestClient(app) as client:
        assert client.get("/api/v1/runs/missing").json() == {"detail": "Session or run not found"}
        created = create_run(client, shopping_request).json()
        assert client.get(f"/api/v1/runs/{created['id']}/report").json() == {
            "detail": "Report is not ready; check the run status and evidence"
        }
        assert client.get(f"/api/v1/runs/{created['id']}/stream?after=-1").json() == {
            "detail": "Invalid request fields: query.after"
        }
        assert client.get(
            f"/api/v1/runs/{created['id']}/stream", headers={"Last-Event-ID": "-1"}
        ).json() == {"detail": "Event cursor must be a nonnegative integer"}
    live = settings.model_copy(update={"data_mode": "live", "model_mode": "live"})
    assert live.blockers()
    for text in live.blockers():
        assert_english_narrative(text)
    for integration in live.integrations():
        assert_english_narrative(integration["name"])
        for text in integration["blockers"]:
            assert_english_narrative(text)


@pytest.mark.parametrize("prompt", [INSTRUCTIONS, PLANNER_PROMPT, REVIEW_PROMPT, AUDIT_PROMPT])
def test_model_prompts_request_english_without_translating_raw_source_text(prompt):
    assert "generated user-facing" in prompt
    assert "English" in prompt
    assert "Preserve raw" in prompt
    assert "original language" in prompt
    assert "Chinese for JD_CN" in INSTRUCTIONS
    assert "Queries in Chinese for JD_CN" in PLANNER_PROMPT


def test_remaining_chinese_literals_are_only_source_protocol_and_search_terms():
    literals = set()
    for source_path in Path(domain.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(source_path.read_text())):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and re.search(r"[\u3400-\u9fff]", node.value)
            ):
                literals.add(node.value)
    assert literals == {
        "笔记本电脑",
        " 体验 续航 发热 售后",
        r"[\d\s.,]+(?:[GgTt][Bb]|元|美元)?",
        "✅ 已登录\n",
        "❌ 未登录\n",
        "续航",
        "发热",
        "噪音",
        "售后",
        "卡顿",
        "故障",
        r"(?<![0-9A-Za-z])(\d{1,3})\s*(?:GB|G)\s*(?:内存|RAM)(?![A-Za-z])",
        r"内存\s*[:：]\s*(\d{1,3})\s*(?:GB|G)(?![A-Za-z])",
        r"(?<![0-9A-Za-z])(\d{1,4})\s*(GB|G|TB|T)\s*(?:固态硬盘|固态|SSD|硬盘|存储)",
        r"(?:固态硬盘|固态|SSD|硬盘|存储容量|存储)\s*[:：]?\s*(\d{1,4})\s*(GB|G|TB|T)",
    }
