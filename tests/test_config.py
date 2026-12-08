
import pytest

from pydantic import ValidationError

from app.config import Settings


def make_settings(**overrides):

    data = {
        "google_client_id": "test-client",
        "google_client_secret": "test-secret",
        "google_refresh_token": "test-token",
        "database_url": (
            "postgresql://test:test@localhost/test"
        ),
    }

    data.update(overrides)

    return Settings(**data)


@pytest.mark.parametrize(
    "field,expected",
    [
        (
            "classifier_model",
            "google:gemini-3.5-flash-lite",
        ),
        (
            "agent_model",
            "google:gemini-3.5-flash-lite",
        ),
        (
            "classifier_fallback_model",
            "google:gemini-3.1-flash-lite",
        ),
        (
            "agent_fallback_model",
            "google:gemini-3.1-flash-lite",
        ),
        ("ai_max_attempts", 2),
        ("ai_initial_delay_seconds", 2.0),
        ("ai_max_delay_seconds", 15.0),
        ("ai_request_timeout_seconds", 30.0),
        ("ai_run_timeout_seconds", 120.0),
        ("ai_request_limit", 10),
        ("ai_fallback_enabled", True),
    ],
)
def test_resilience_defaults(field, expected):

    # Inspect declared defaults independently
    # of local environment overrides.
    actual = Settings.model_fields[field].default

    assert actual == expected


@pytest.mark.parametrize(
    "field,value",
    [
        ("ai_max_attempts", 0),
        ("ai_max_attempts", 6),
        ("ai_initial_delay_seconds", 0),
        ("ai_initial_delay_seconds", -1),
        ("ai_max_delay_seconds", 0),
        ("ai_max_delay_seconds", -1),
        ("ai_request_timeout_seconds", 0),
        ("ai_request_timeout_seconds", -1),
        ("ai_run_timeout_seconds", 0),
        ("ai_run_timeout_seconds", -1),
        ("ai_request_limit", 0),
        ("ai_request_limit", -1),
    ],
)
def test_invalid_resilience_settings(
    field,
    value,
):

    with pytest.raises(ValidationError):
        make_settings(**{field: value})


@pytest.mark.parametrize(
    "attempts",
    [1, 2, 5],
)
def test_valid_attempt_boundaries(attempts):

    result = make_settings(
        ai_max_attempts=attempts
    )

    assert result.ai_max_attempts == attempts


def test_fallback_can_be_disabled():

    result = make_settings(
        ai_fallback_enabled=False
    )

    assert result.ai_fallback_enabled is False
