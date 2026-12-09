from unittest.mock import Mock, call

import pytest

from app import reconciliation
from app.gmail import ESCALATED_LABEL, PROCESSED_LABEL
from app.pipeline import repair_delivery_labels


@pytest.fixture
def environment(monkeypatch):
    database = Mock()
    gmail = Mock()
    row = {
        "gmail_message_id": "incoming",
        "outbound_message_id": "<outbound@example.com>",
        "delivery_sender": "support@example.com",
        "delivery_decision": {"action": "escalate", "reply": "We will review."},
        "gmail_thread_id": "thread",
    }
    database.take_due_delivery_reviews.return_value = [row]
    database.take_due_delivery_labels.return_value = []
    monkeypatch.setattr(reconciliation, "db", database)
    return database, gmail, row


def test_positive_evidence_confirms_without_resending(environment):
    database, gmail, row = environment
    gmail.find_sent_reply.return_value = "sent"
    reconciliation.reconcile_deliveries(gmail)
    gmail.find_sent_reply.assert_called_once_with(
        row["gmail_thread_id"],
        row["outbound_message_id"],
        row["delivery_sender"],
        row["delivery_decision"]["reply"],
    )
    database.confirm_delivery.assert_called_once_with(
        "incoming", row["outbound_message_id"], "sent"
    )
    gmail.send_prepared_reply.assert_not_called()
    gmail.send_reply.assert_not_called()


@pytest.mark.parametrize("error", [None, TimeoutError("lookup failed")])
def test_absence_or_lookup_error_never_authorizes_resend(environment, error):
    database, gmail, _row = environment
    gmail.find_sent_reply.return_value = None
    gmail.find_sent_reply.side_effect = error
    reconciliation.reconcile_deliveries(gmail)
    database.confirm_delivery.assert_not_called()
    gmail.send_prepared_reply.assert_not_called()
    gmail.send_reply.assert_not_called()
    gmail.add_label.assert_not_called()


def test_repair_escalation_before_processed_label(monkeypatch):
    from app import pipeline

    database = Mock()
    gmail = Mock()
    monkeypatch.setattr(pipeline, "db", database)
    repair_delivery_labels(gmail, "incoming", {"action": "escalate"})
    assert gmail.add_label.call_args_list == [
        call("incoming", ESCALATED_LABEL),
        call("incoming", PROCESSED_LABEL),
    ]
    database.mark_delivery_labels_applied.assert_called_once_with("incoming")


def test_escalation_label_failure_does_not_mark_completed(monkeypatch):
    from app import pipeline

    database = Mock()
    gmail = Mock()
    gmail.add_label.side_effect = TimeoutError("label failed")
    monkeypatch.setattr(pipeline, "db", database)
    with pytest.raises(TimeoutError):
        repair_delivery_labels(gmail, "incoming", {"action": "escalate"})
    gmail.add_label.assert_called_once_with("incoming", ESCALATED_LABEL)
    database.mark_delivery_labels_applied.assert_not_called()


def test_pending_labels_repaired_independently_of_inbox(environment, monkeypatch):
    database, gmail, row = environment
    database.take_due_delivery_reviews.return_value = []
    database.take_due_delivery_labels.return_value = [
        {"gmail_message_id": "archived", "result": row["delivery_decision"]}
    ]
    repair = Mock()
    monkeypatch.setattr(reconciliation, "repair_delivery_labels", repair)
    reconciliation.reconcile_deliveries(gmail)
    repair.assert_called_once_with(gmail, "archived", row["delivery_decision"])
    gmail.send_prepared_reply.assert_not_called()


@pytest.mark.asyncio
async def test_async_reconciliation_stops_between_rows_on_cancellation(environment):
    import asyncio
    import threading

    database, gmail, row = environment
    database.take_due_delivery_reviews.return_value = [row, dict(row)]
    started = threading.Event()
    release = threading.Event()

    def find(*args):
        started.set()
        if not release.wait(5):
            raise TimeoutError("Test did not release lookup")
        return None

    gmail.find_sent_reply.side_effect = find
    task = asyncio.create_task(reconciliation.reconcile_deliveries_async(gmail))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        gmail.find_sent_reply.assert_called_once()
        database.take_due_delivery_labels.assert_not_called()
        gmail.send_prepared_reply.assert_not_called()
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
