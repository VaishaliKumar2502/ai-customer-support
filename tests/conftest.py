import os
from urllib.parse import urlsplit

import psycopg
import pytest
from googleapiclient.http import BatchHttpRequest, HttpRequest
from pydantic_ai import models


def pytest_sessionstart(session):
    """Require an explicitly selected, disposable local integration database."""
    if os.getenv("RUN_DB_INTEGRATION") != "1":
        return

    test_url = os.getenv("TEST_DATABASE_URL", "")
    try:
        parsed = urlsplit(test_url)
        valid = (
            parsed.scheme == "postgresql"
            and parsed.hostname == "127.0.0.1"
            and parsed.port is not None
            and parsed.path == "/ai_customer_support_test"
            and not parsed.query
            and not parsed.fragment
            and bool(parsed.username)
        )
    except ValueError:
        valid = False

    if not valid or os.getenv("PGHOSTADDR") or os.getenv("PGSERVICE"):
        pytest.exit(
            "Integration tests require TEST_DATABASE_URL for a disposable "
            "PostgreSQL database named ai_customer_support_test on 127.0.0.1, "
            "with an explicit port and no query options. Unset PGHOSTADDR "
            "and PGSERVICE. Never use the application database.",
            returncode=4,
        )

    # Set the URL before test modules import the application's settings.
    os.environ["DATABASE_URL"] = test_url
    from app.config import settings

    if settings.database_url != test_url:
        pytest.exit("Application did not select the test database", returncode=4)


@pytest.fixture(autouse=True)
def prevent_live_model_requests(monkeypatch):
    """Prevent accidental live AI requests during tests."""
    monkeypatch.setattr(models, "ALLOW_MODEL_REQUESTS", False)


@pytest.fixture(autouse=True)
def prevent_live_gmail_requests(monkeypatch):
    """Block real Gmail client creation and Google API request execution."""
    from app import gmail

    def blocked(*args, **kwargs):
        pytest.fail("Live Google/Gmail requests are forbidden during tests")

    monkeypatch.setattr(gmail, "build", blocked)
    monkeypatch.setattr(HttpRequest, "execute", blocked)
    monkeypatch.setattr(BatchHttpRequest, "execute", blocked)


@pytest.fixture(autouse=True)
def prevent_database_requests_in_unit_tests(monkeypatch, request):
    """Allow real PostgreSQL connections only in opted-in integration tests."""
    if (
        request.node.get_closest_marker("integration") is not None
        and os.getenv("RUN_DB_INTEGRATION") == "1"
    ):
        return

    def blocked(*args, **kwargs):
        pytest.fail("Live database connections are forbidden in offline tests")

    monkeypatch.setattr(psycopg, "connect", blocked)
    monkeypatch.setattr(psycopg.Connection, "connect", blocked)
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", blocked)
