
import pytest

from app.config import settings

from app.ai.deferral import (
    DeferralPlan,
    calculate_deferral_delay,
    build_deferral_plan,
)

from app.ai.quota_controller import QuotaDeferred

from app.ai.quota_store import QuotaStorageUnavailable


@pytest.fixture(autouse=True)
def deferral_settings(monkeypatch):

    monkeypatch.setattr(
        settings,
        "ai_deferral_min_seconds",
        30,
    )

    monkeypatch.setattr(
        settings,
        "ai_deferral_default_seconds",
        60,
    )

    monkeypatch.setattr(
        settings,
        "ai_deferral_buffer_seconds",
        5,
    )

    monkeypatch.setattr(
        settings,
        "ai_quota_storage_retry_seconds",
        120,
    )


@pytest.mark.parametrize(
    "retry_after,expected",
    [
        (0, 30),
        (1, 30),
        (10, 30),
        (25, 30),
        (26, 31),
        (30, 35),
        (60, 65),
        (60.2, 66),
        (3600, 3605),
        (86400, 86405),
        (None, 65),
        (-1, 65),
        (float("nan"), 65),
        (float("inf"), 65),
        (float("-inf"), 65),
    ],
)
def test_deferral_delay(
    retry_after,
    expected,
):

    assert calculate_deferral_delay(
        retry_after
    ) == expected


@pytest.mark.parametrize(
    "reason",
    [
        "rpm",
        "tpm",
        "cooldown",
        "daily-quota",
        "admission-timeout",
    ],
)
def test_temporary_quota_failure_is_deferred(
    reason,
):

    error = QuotaDeferred(
        "primary",
        reason,
        120,
    )

    plan = build_deferral_plan(error)

    assert plan == DeferralPlan(
        reason=reason,
        delay_seconds=125,
    )


def test_oversized_request_is_not_deferred():

    error = QuotaDeferred(
        "primary",
        "request-too-large",
        None,
    )

    assert build_deferral_plan(
        error
    ) is None


def test_storage_failure_is_deferred():

    error = QuotaStorageUnavailable(
        "Temporary database outage"
    )

    assert build_deferral_plan(
        error
    ) == DeferralPlan(
        reason="quota-storage-unavailable",
        delay_seconds=125,
    )


@pytest.mark.parametrize(
    "error",
    [
        ValueError("Programming error"),
        RuntimeError("Unexpected error"),
        TypeError("Invalid type"),
    ],
)
def test_unrelated_errors_are_not_deferred(
    error,
):

    assert build_deferral_plan(
        error
    ) is None
