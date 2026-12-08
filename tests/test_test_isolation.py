import psycopg
import pytest
from googleapiclient.http import BatchHttpRequest, HttpRequest
from pydantic_ai import models

from app import gmail


def test_live_model_requests_are_disabled():
    assert models.ALLOW_MODEL_REQUESTS is False


def test_live_gmail_client_creation_is_blocked():
    with pytest.raises(pytest.fail.Exception, match="Live Google/Gmail"):
        gmail.build("gmail", "v1")


@pytest.mark.parametrize("request_type", [HttpRequest, BatchHttpRequest])
def test_live_google_api_execution_is_blocked(request_type):
    with pytest.raises(pytest.fail.Exception, match="Live Google/Gmail"):
        request_type.execute(None)


def test_live_database_connection_is_blocked():
    with pytest.raises(pytest.fail.Exception, match="Live database connections"):
        psycopg.connect()


@pytest.mark.asyncio
async def test_live_async_database_connection_is_blocked():
    with pytest.raises(pytest.fail.Exception, match="Live database connections"):
        await psycopg.AsyncConnection.connect()
