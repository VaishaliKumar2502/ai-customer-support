
import pytest

from pydantic_ai import models


@pytest.fixture(autouse=True)
def prevent_live_model_requests(monkeypatch):
    """Prevent accidental live AI requests during tests."""

    monkeypatch.setattr(
        models,
        "ALLOW_MODEL_REQUESTS",
        False,
    )
