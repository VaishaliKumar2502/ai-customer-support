import os
from uuid import uuid4

import psycopg
import pytest

from app import db

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_DB_INTEGRATION") != "1",
        reason="Database integration tests are opt-in",
    ),
]

DECISION = {
    "action": "escalate",
    "section": "shelving",
    "reply": "A colleague will review your request.",
    "proposed_action": "ship-panels",
    "reason": "Review required",
}


@pytest.fixture
def delivery():
    prefix = f"delivery-test-{uuid4().hex}"
    ticket = db.upsert_ticket(prefix, "customer@example.com", "Synthetic test")
    incoming = f"{prefix}-incoming"
    event = db.start_event(incoming)
    outbound = f"<{prefix}@example.com>"
    sent = f"{prefix}-sent"
    yield prefix, ticket, incoming, event, outbound, sent
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM events WHERE gmail_message_id LIKE %s", (prefix + "%",)
        )
        conn.execute("DELETE FROM tickets WHERE id = %s", (ticket,))


def prepare(delivery):
    _prefix, ticket, incoming, event, outbound, _sent = delivery
    db.prepare_delivery(
        incoming,
        event["claim_token"],
        ticket_id=ticket,
        outbound_message_id=outbound,
        sender="support@example.com",
        decision=DECISION,
    )


def read(incoming):
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM events WHERE gmail_message_id = %s", (incoming,)
        ).fetchone()


def expire(incoming):
    with db.connect() as conn:
        conn.execute(
            "UPDATE events SET lease_expires_at = clock_timestamp() - interval '1 second' WHERE gmail_message_id = %s",
            (incoming,),
        )


def test_durable_payload_and_single_authorization(delivery):
    prepare(delivery)
    _prefix, ticket, incoming, event, outbound, _sent = delivery
    saved = read(incoming)
    assert saved["outbound_message_id"] == outbound
    assert saved["delivery_ticket_id"] == ticket
    assert saved["delivery_decision"] == DECISION
    assert saved["delivery_started_at"] is not None
    with pytest.raises(db.LostEventClaim):
        prepare(delivery)
    with pytest.raises(db.LostEventClaim):
        db.finish_event(event["id"], "processed", DECISION, event["claim_token"])


def test_confirm_commits_receipt_message_and_ticket(delivery):
    prepare(delivery)
    _prefix, ticket, incoming, event, outbound, sent = delivery
    assert db.confirm_delivery(
        incoming, outbound, sent, claim_token=event["claim_token"]
    )
    saved = read(incoming)
    assert saved["status"] == "processed"
    assert saved["outbound_gmail_id"] == sent
    assert saved["result"] == DECISION
    assert saved["claim_token"] is None
    assert saved["delivery_confirmed_at"] is not None
    with db.connect() as conn:
        message = conn.execute(
            "SELECT * FROM messages WHERE gmail_message_id = %s", (sent,)
        ).fetchone()
        current = conn.execute(
            "SELECT * FROM tickets WHERE id = %s", (ticket,)
        ).fetchone()
    assert message["body"] == DECISION["reply"]
    assert message["direction"] == "out"
    assert current["status"] == "escalated"
    assert current["proposed_action"] == "ship-panels"
    assert db.start_event(incoming) is None
    assert not db.confirm_delivery(incoming, outbound, sent)


def test_failed_transaction_rolls_back_event_and_ticket(delivery):
    prepare(delivery)
    _prefix, ticket, incoming, event, outbound, sent = delivery
    db.save_message(ticket, sent, "in", "customer@example.com", "Collision")
    with pytest.raises(psycopg.errors.UniqueViolation):
        db.confirm_delivery(incoming, outbound, sent, claim_token=event["claim_token"])
    saved = read(incoming)
    assert saved["status"] == "processing"
    assert saved["outbound_gmail_id"] is None
    with db.connect() as conn:
        current = conn.execute(
            "SELECT status FROM tickets WHERE id = %s", (ticket,)
        ).fetchone()
    assert current["status"] == "open"


def test_expired_worker_cannot_confirm_but_review_can_reconcile(delivery):
    prepare(delivery)
    _prefix, _ticket, incoming, event, outbound, sent = delivery
    expire(incoming)
    with pytest.raises(db.LostEventClaim):
        db.confirm_delivery(incoming, outbound, sent, claim_token=event["claim_token"])
    assert not db.confirm_delivery(incoming, outbound, sent)
    db.recover_expired_events()
    assert read(incoming)["status"] == "review"
    assert db.start_event(incoming) is None
    due = db.take_due_delivery_reviews(limit=100)
    assert any(row["gmail_message_id"] == incoming for row in due)
    assert not any(
        row["gmail_message_id"] == incoming
        for row in db.take_due_delivery_reviews(limit=100)
    )
    assert not db.confirm_delivery(incoming, "<wrong@example.com>", sent)
    assert db.confirm_delivery(incoming, outbound, sent)
    assert read(incoming)["status"] == "processed"


def test_pending_delivery_blocks_another_send_on_ticket(delivery):
    prepare(delivery)
    prefix, ticket, incoming, event, outbound, sent = delivery
    other = db.start_event(prefix + "-other")
    kwargs = {
        "ticket_id": ticket,
        "outbound_message_id": f"<{prefix}-other@example.com>",
        "sender": "support@example.com",
        "decision": DECISION,
    }
    with pytest.raises(db.ThreadDeliveryPending):
        db.prepare_delivery(prefix + "-other", other["claim_token"], **kwargs)
    db.confirm_delivery(incoming, outbound, sent, claim_token=event["claim_token"])
    with pytest.raises(db.ThreadDeliveryPending):
        db.prepare_delivery(prefix + "-other", other["claim_token"], **kwargs)
    db.mark_delivery_labels_applied(incoming)
    db.prepare_delivery(prefix + "-other", other["claim_token"], **kwargs)


def test_label_repair_survives_restarts_and_is_idempotent(delivery):
    prepare(delivery)
    _prefix, _ticket, incoming, event, outbound, sent = delivery
    db.confirm_delivery(incoming, outbound, sent, claim_token=event["claim_token"])
    assert db.get_pending_delivery_result(incoming) == DECISION
    assert any(
        row["gmail_message_id"] == incoming
        for row in db.take_due_delivery_labels(limit=100)
    )
    assert not any(
        row["gmail_message_id"] == incoming
        for row in db.take_due_delivery_labels(limit=100)
    )
    db.mark_delivery_labels_applied(incoming)
    timestamp = read(incoming)["labels_applied_at"]
    db.mark_delivery_labels_applied(incoming)
    assert read(incoming)["labels_applied_at"] == timestamp
    assert db.get_pending_delivery_result(incoming) is None


def test_legacy_ambiguous_event_is_not_automatically_reconciled(delivery):
    _prefix, _ticket, incoming, event, outbound, sent = delivery
    db.begin_delivery(incoming, event["claim_token"])
    db.fail_event(event["id"], "TimeoutError", event["claim_token"])
    assert read(incoming)["status"] == "review"
    assert not any(
        row["gmail_message_id"] == incoming
        for row in db.take_due_delivery_reviews(limit=100)
    )
    assert not db.confirm_delivery(incoming, outbound, sent)


def test_manual_closure_does_not_enable_resend_or_claim(delivery):
    prepare(delivery)
    prefix, ticket, incoming, event, outbound, sent = delivery
    db.fail_event(event["id"], "TimeoutError", event["claim_token"])
    assert db.close_delivery_review(incoming, "Operator handled case manually")
    assert not db.close_delivery_review(incoming, "Do not overwrite original note")
    saved = read(incoming)
    assert saved["status"] == "review"
    assert saved["delivery_review_closed_at"] is not None
    assert saved["outbound_gmail_id"] is None
    assert db.start_event(incoming) is None
    assert not db.confirm_delivery(incoming, outbound, sent)
    assert not any(
        row["gmail_message_id"] == incoming
        for row in db.take_due_delivery_reviews(limit=100)
    )
    other = db.start_event(prefix + "-other")
    db.prepare_delivery(
        prefix + "-other",
        other["claim_token"],
        ticket_id=ticket,
        outbound_message_id=f"<{prefix}-other@example.com>",
        sender="support@example.com",
        decision=DECISION,
    )
