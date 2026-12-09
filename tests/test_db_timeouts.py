import os
from unittest.mock import Mock

import psycopg
import pytest

from app import db
from app.config import settings


def test_connect_sets_session_timeouts(monkeypatch):
    connect = Mock()
    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setattr(
        settings, "database_url", "postgresql://ci:ci@127.0.0.1:5432/test"
    )
    monkeypatch.setattr(settings, "db_connect_timeout_seconds", 5)
    monkeypatch.setattr(settings, "db_statement_timeout_seconds", 15)
    monkeypatch.setattr(settings, "db_lock_timeout_seconds", 3)
    assert db.connect() is connect.return_value
    assert connect.call_args.kwargs["connect_timeout"] == 5
    sql, values = connect.return_value.execute.call_args.args
    assert "set_config('statement_timeout'" in sql
    assert "set_config('lock_timeout'" in sql
    assert values == ("15000", "3000")


def test_connect_closes_if_session_initialization_fails(monkeypatch):
    connect = Mock()
    connect.return_value.execute.side_effect = RuntimeError("Cannot configure timeouts")
    monkeypatch.setattr(
        settings, "database_url", "postgresql://ci:ci@127.0.0.1:5432/test"
    )
    monkeypatch.setattr(psycopg, "connect", connect)
    with pytest.raises(RuntimeError, match="Cannot configure timeouts"):
        db.connect()
    connect.return_value.close.assert_called_once()


def test_supabase_transaction_pooler_is_rejected(monkeypatch):
    connect = Mock()
    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql://ci:ci@aws-0-test.pooler.supabase.com:6543/postgres",
    )
    with pytest.raises(ValueError, match="session-pooler"):
        db.connect()
    connect.assert_not_called()


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_DB_INTEGRATION") != "1", reason="Requires disposable PostgreSQL"
)
def test_real_database_statement_deadline(monkeypatch):
    monkeypatch.setattr(settings, "db_statement_timeout_seconds", 1)
    monkeypatch.setattr(settings, "db_lock_timeout_seconds", 1)
    with db.connect() as conn:
        assert (
            conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"]
            == "1s"
        )
        assert conn.execute("SHOW lock_timeout").fetchone()["lock_timeout"] == "1s"
        with pytest.raises(psycopg.errors.QueryCanceled):
            conn.execute("SELECT pg_sleep(3)")
        assert conn.execute("SELECT 1 AS ok").fetchone()["ok"] == 1
