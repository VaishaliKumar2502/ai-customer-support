from scripts.summarize_token_usage import summarize


def test_report_keeps_admission_and_usage_separate():
    report = summarize(
        [
            "INFO ai_quota_admitted model=a input_tokens=100 wait_seconds=2.0",
            "INFO ai_quota_admitted model=a input_tokens=100 wait_seconds=2.0",
            "INFO ai_token_usage model=a estimated_input_tokens=101 "
            "actual_input_tokens=50 reservation_ratio=2.02",
        ]
    )["a"]
    assert report["admitted_attempts_in_log"] == 2
    assert report["total_reserved_input_tokens_in_log"] == 200
    assert report["usage_samples"] == 1
    assert report["median_ratio"] == 2.02
    assert report["underestimated_samples"] == 0


def test_report_groups_models_and_detects_underestimation():
    report = summarize(
        [
            "ai_token_usage model=a estimated_input_tokens=50 actual_input_tokens=100",
            "ai_token_usage model=b estimated_input_tokens=200 actual_input_tokens=100",
            "ai_token_usage model=b estimated_input_tokens=100 actual_input_tokens=100",
        ]
    )
    assert report["a"]["underestimated_samples"] == 1
    assert report["b"]["median_ratio"] == 1.5
    assert report["b"]["underestimated_samples"] == 0


def test_report_ignores_zero_usage_and_unrelated_lines():
    report = summarize(
        [
            "ai_quota_admitted model=a input_tokens=100 wait_seconds=2.0",
            "ai_token_usage model=a estimated_input_tokens=100 actual_input_tokens=0",
            "HTTP/1.1 503 Service Unavailable",
        ]
    )["a"]
    assert report["usage_samples"] == 0
    assert report["median_ratio"] is None
    assert summarize(["unrelated"]) == {}
