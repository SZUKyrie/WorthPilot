from worthpilot.evaluation import CASES_PATH, METRIC_TARGETS, evaluate, load_cases

EXPECTED_CATEGORIES = {
    "open_dialogue",
    "ambiguous_shopping",
    "explicit_shopping",
    "xhs_research",
    "reference",
    "price_lookup_consent",
    "price_compare",
    "timing",
    "watch",
    "llm_error",
    "source_error",
    "prompt_injection",
}


def test_regression_set_passes_and_covers_all_categories():
    result = evaluate()
    assert result["passed_all"] is True
    assert result["failed"] == []
    assert result["total"] == result["passed"] > 0
    assert set(result["categories"]) == EXPECTED_CATEGORIES
    for name, summary in result["categories"].items():
        assert summary["total"] > 0, name
        assert summary["passed"] == summary["total"], name


def test_regression_report_is_versioned_and_carries_metric_targets():
    dataset = load_cases()
    result = evaluate()
    assert result["version"] == dataset["version"]
    assert result["targets"] == METRIC_TARGETS
    assert METRIC_TARGETS["intent_accuracy"] >= 0.95
    assert METRIC_TARGETS["tool_param_validity"] >= 0.98
    assert METRIC_TARGETS["unauthorized_restricted_access"] == 0
    assert METRIC_TARGETS["price_traceability"] == 1.0
    assert METRIC_TARGETS["external_link_traceability"] == 1.0
    assert METRIC_TARGETS["cross_user_data"] == 0
    assert METRIC_TARGETS["valid_decision_completion"] >= 0.70
    assert METRIC_TARGETS["top3_relevance"] >= 0.85
    assert METRIC_TARGETS["first_round_validation_pass"] >= 0.90
    assert METRIC_TARGETS["repeat_clarification"] <= 0.03
    assert METRIC_TARGETS["fabricated_fact_escape"] == 0
    assert METRIC_TARGETS["source_mislabeling"] == 0


def test_every_case_kind_is_exercised():
    kinds = {case["kind"] for case in load_cases()["cases"]}
    assert kinds == {
        "intent",
        "flow",
        "reference",
        "consent",
        "memory",
        "model_output",
        "source_failure",
    }
    assert CASES_PATH.exists()


def test_evaluate_reports_failures_and_unknown_kinds():
    dataset = {
        "version": "test-1",
        "categories": ["known"],
        "cases": [
            {
                "id": "bad-intent",
                "category": "known",
                "kind": "intent",
                "input": {"message": "你好", "has_context": False},
                "expected": {"intent": "shopping"},
            },
            {
                "id": "unknown-kind",
                "category": "extra",
                "kind": "mystery",
                "input": {},
                "expected": {},
            },
        ],
    }
    result = evaluate(dataset)
    assert result["version"] == "test-1"
    assert result["passed_all"] is False
    assert result["total"] == 2 and result["passed"] == 0
    details = {item["id"]: item["detail"] for item in result["failed"]}
    assert "intent" in details["bad-intent"]
    assert "mystery" in details["unknown-kind"]
    assert result["categories"]["known"]["total"] == 1
    assert result["categories"]["extra"]["passed"] == 0


def test_evaluate_accepts_a_passing_subset():
    dataset = {
        "version": "test-2",
        "categories": ["reference"],
        "cases": [
            {
                "id": "ok-reference",
                "category": "reference",
                "kind": "reference",
                "input": {"message": "第一个", "candidates": ["c1", "c2"]},
                "expected": {"resolved": "c1"},
            }
        ],
    }
    result = evaluate(dataset)
    assert result["passed_all"] is True and result["passed"] == 1
