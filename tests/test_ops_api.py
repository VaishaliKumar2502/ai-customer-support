import os
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import ops
from app.main import create_app
from app.release_policy import require_autonomous_delivery


def test_liveness_does_not_check_database(monkeypatch):
    probe = Mock(side_effect=RuntimeError("database offline"))
    monkeypatch.setattr(ops, "verify_readiness", probe)
    with TestClient(create_app(live_ops=True)) as client:
        for path in ("/health", "/health/live"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}
    probe.assert_not_called()


def test_readiness_success(monkeypatch):
    probe = Mock()
    monkeypatch.setattr(ops, "verify_readiness", probe)
    with TestClient(create_app(live_ops=True)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["scope"] == "database_and_configuration"
    probe.assert_called_once_with()


def test_readiness_failure_does_not_leak_secrets(monkeypatch):
    monkeypatch.setattr(
        ops,
        "verify_readiness",
        Mock(side_effect=RuntimeError("private-connection-url")),
    )
    with TestClient(create_app(live_ops=True)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert "private-connection-url" not in response.text


def test_summary_success(monkeypatch):
    counts = {"events": {"processed": 2}, "tickets": {"escalated": 1}}
    monkeypatch.setattr(ops, "operational_summary", Mock(return_value=counts))
    with TestClient(create_app(live_ops=True)) as client:
        response = client.get("/ops/summary")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", **counts}


def test_summary_failure_is_not_reported_as_zero(monkeypatch):
    monkeypatch.setattr(
        ops, "operational_summary", Mock(side_effect=RuntimeError("private-value"))
    )
    with TestClient(create_app(live_ops=True)) as client:
        response = client.get("/ops/summary")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert "private-value" not in response.text


def test_summary_queries_use_read_only_transaction(monkeypatch):
    from app import db

    connection = MagicMock()
    connection.__enter__.return_value = connection
    events = {"total": 2, "processed": 1, "review": 1}
    tickets = {"total": 1, "escalated": 1}
    connection.execute.side_effect = [
        Mock(),
        Mock(**{"fetchone.return_value": events}),
        Mock(**{"fetchone.return_value": tickets}),
    ]
    monkeypatch.setattr(db, "connect", Mock(return_value=connection))
    assert ops.operational_summary() == {"events": events, "tickets": tickets}
    assert connection.execute.call_args_list[0].args == ("SET TRANSACTION READ ONLY",)
    connection.transaction.assert_called_once_with()


def _mock_readiness(monkeypatch, tables, sections):
    from app import db, production_checks

    validator = Mock()
    monkeypatch.setattr(
        production_checks, "validate_production_configuration", validator
    )
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.execute.side_effect = [
        Mock(),
        Mock(**{"fetchall.return_value": tables}),
        Mock(),
        Mock(**{"fetchall.return_value": sections}),
    ]
    monkeypatch.setattr(db, "connect", Mock(return_value=connection))
    return validator, connection


def test_readiness_checks_tables_and_knowledge(monkeypatch):
    tables = [{"name": name, "present": True} for name in ops.REQUIRED_TABLES]
    sections = [{"section": name} for name in ops.REQUIRED_SECTIONS]
    validator, connection = _mock_readiness(monkeypatch, tables, sections)
    ops.verify_readiness()
    validator.assert_called_once_with()
    assert connection.execute.call_args_list[0].args == ("SET TRANSACTION READ ONLY",)
    assert connection.execute.call_count == 4


def test_missing_table_is_not_ready(monkeypatch):
    tables = [{"name": name, "present": True} for name in ops.REQUIRED_TABLES[1:]]
    _mock_readiness(monkeypatch, tables, [])
    with pytest.raises(ops.NotReady, match="table missing"):
        ops.verify_readiness()


def test_missing_knowledge_is_not_ready(monkeypatch):
    tables = [{"name": name, "present": True} for name in ops.REQUIRED_TABLES]
    _mock_readiness(monkeypatch, tables, [])
    with pytest.raises(ops.NotReady, match="knowledge section missing"):
        ops.verify_readiness()


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_DB_INTEGRATION") != "1",
    reason="Database integration tests are opt-in",
)
def test_summary_counts_abandoned_leases_and_open_reviews():
    from app import db

    prefix = f"ops-test-{uuid4().hex}"
    before = ops.operational_summary()["events"]
    try:
        with db.connect() as conn:
            conn.execute(
                """INSERT INTO public.events
                   (gmail_message_id, status, lease_expires_at, review_reason)
                   VALUES
                   (%s, 'processing', NULL, NULL),
                   (%s, 'processing', now() - interval '1 hour', NULL),
                   (%s, 'processing', now() + interval '1 day', NULL),
                   (%s, 'review', NULL, 'retry-budget-exhausted'),
                   (%s, 'review', NULL, 'legacy-delivery-outcome-unknown')""",
                tuple(f"{prefix}-{i}" for i in range(5)),
            )
        assert db.close_delivery_review(f"{prefix}-4", "Synthetic manual handling")
        after = ops.operational_summary()["events"]
        assert after["total"] == before["total"] + 5
        assert after["processing"] == before["processing"] + 3
        assert after["expired_leases"] == before["expired_leases"] + 2
        assert after["review"] == before["review"] + 2
        assert after["open_reviews"] == before["open_reviews"] + 1
    finally:
        with db.connect() as conn:
            conn.execute(
                "DELETE FROM public.events WHERE gmail_message_id LIKE %s",
                (prefix + "-%",),
            )


def test_replay_is_credential_free_and_never_checks_database(monkeypatch):
    probe = Mock(side_effect=AssertionError("Unexpected database call"))
    monkeypatch.setattr(ops, "verify_readiness", probe)
    monkeypatch.setattr(ops, "operational_summary", probe)
    with TestClient(create_app()) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/portfolio/mode").json() == {
            "mode": "replay",
            "autonomous_delivery_allowed": False,
        }
        for path in ("/health/ready", "/ops/summary"):
            response = client.get(path)
            assert response.status_code == 503
            assert response.json()["status"] == "disabled"
    probe.assert_not_called()


def test_public_dashboard_projection_is_consistent():
    with TestClient(create_app()) as client:
        html = client.get("/dashboard/")
        assert html.status_code == 200
        assert "Quality &amp; Operations" in html.text
        assert client.get("/dashboard/styles.css").status_code == 200
        assert client.get("/dashboard/dashboard.js").status_code == 200
        response = client.get("/dashboard/evaluation.json")
        assert response.status_code == 200
        data = response.json()
        assert client.post("/ops/summary", json={}).status_code == 405
    assert data["kind"] == "historical_evaluation_replay"
    assert len(data["cases"]) == data["candidate"]["total"] == 24
    assert len({row["name"] for row in data["cases"]}) == 24
    assert data["candidate"]["strict_quality_gate"] == "failed"
    assert data["candidate"]["routing_gate"] == "passed"
    assert sum(not row["failed_assertions"] for row in data["cases"]) == 20
    assert sum(len(row["failed_assertions"]) for row in data["cases"]) == 12
    for dimension, count in data["candidate"]["dimension_pass_counts"].items():
        assert (
            sum(row["dimensions"][dimension] == "pass" for row in data["cases"])
            == count
        )
    for row in data["cases"]:
        assert not {"input", "email", "reply", "evidence", "notes"} & row.keys()
    assert "@example.com" not in response.text


def test_live_operations_reject_unexpected_host():
    with TestClient(create_app(live_ops=True)) as client:
        response = client.get("/health/live", headers={"Host": "untrusted.example"})
        assert response.status_code == 400


def test_autonomous_delivery_is_disabled():
    with pytest.raises(RuntimeError, match="Unattended email delivery is disabled"):
        require_autonomous_delivery()
