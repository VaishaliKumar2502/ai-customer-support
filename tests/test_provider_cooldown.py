
import pytest

from pydantic_ai.exceptions import (
    ModelRateLimitError,
    ModelOverloadedError,
)

from app.config import settings

from app.ai.provider_cooldown import (
    get_cooldown_seconds,
)


@pytest.fixture(autouse=True)
def cooldown_settings(monkeypatch):

    monkeypatch.setattr(
        settings,
        "ai_provider_cooldown_seconds",
        60,
    )


@pytest.mark.parametrize(
    "retry_after,expected",
    [
        (5, 5.0),
        (60, 60.0),
        (120, 120.0),
        (0.5, 0.5),
        (None, 60.0),
        (0, 60.0),
        (-1, 60.0),
    ],
)
def test_rate_limit_cooldown(
    retry_after,
    expected,
):

    error = ModelRateLimitError(
        "primary",
        "Simulated rate limit",
        retry_after=retry_after,
    )

    assert (
        get_cooldown_seconds(error)
        == expected
    )


def test_overload_not_treated_as_rate_limit():

    error = ModelOverloadedError(
        "primary",
        "Simulated overload",
        retry_after=10,
    )

    assert (
        get_cooldown_seconds(error)
        is None
    )


def test_programming_error_does_not_open_cooldown():

    assert get_cooldown_seconds(
        ValueError("Invalid input")
    ) is None
