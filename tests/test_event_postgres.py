
import os

from uuid import uuid4

import pytest

from app import db


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_DB_INTEGRATION") != "1",
        reason="Database integration tests are opt-in",
    ),
]


# --------------------------------------------------
# Fixtures and database helpers
# --------------------------------------------------

@pytest.fixture
def message_id():

    value = f"integration-event-{uuid4().hex}"

    yield value

    # Delete only this test's synthetic event.
    with db.connect() as conn:

        conn.execute(
            """
            DELETE FROM events
            WHERE gmail_message_id = %s
            """,
            (value,),
        )


def read_event(message_id):

    with db.connect() as conn:

        return conn.execute(
            """
            SELECT *
            FROM events
            WHERE gmail_message_id = %s
            """,
            (message_id,),
        ).fetchone()


def make_deferred_event_due(message_id):

    with db.connect() as conn:

        conn.execute(
            """
            UPDATE events

            SET next_attempt_at =
                clock_timestamp()
                - interval '1 second'

            WHERE gmail_message_id = %s
            """,
            (message_id,),
        )


def expire_event_lease(message_id):

    with db.connect() as conn:

        conn.execute(
            """
            UPDATE events

            SET lease_expires_at =
                clock_timestamp()
                - interval '1 second'

            WHERE gmail_message_id = %s
            """,
            (message_id,),
        )


# --------------------------------------------------
# 1. Deferred email lifecycle
# --------------------------------------------------

def test_deferral_preserves_attempt_budget(message_id):

    event = db.start_event(message_id)

    assert event is not None

    assert event["attempts"] == 1

    assert event["claim_token"] is not None

    db.defer_event(
        event["id"],
        reason="daily-quota",
        delay_seconds=3600,
        claim_token=event["claim_token"],
    )

    saved = read_event(message_id)

    assert saved["status"] == "deferred"

    assert saved["attempts"] == 0

    assert saved["deferral_count"] == 1

    assert saved["deferred_reason"] == "daily-quota"

    assert saved["next_attempt_at"] is not None

    # Deferral must release worker ownership.
    assert saved["claim_token"] is None

    assert saved["lease_expires_at"] is None


def test_future_deferred_event_cannot_be_claimed(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    db.defer_event(
        event["id"],
        reason="rpm",
        delay_seconds=3600,
        claim_token=event["claim_token"],
    )

    assert db.start_event(message_id) is None

    saved = read_event(message_id)

    assert saved["status"] == "deferred"

    assert saved["claim_token"] is None


def test_due_deferred_event_can_be_claimed(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    original_claim_token = event["claim_token"]

    db.defer_event(
        event["id"],
        reason="rpm",
        delay_seconds=3600,
        claim_token=original_claim_token,
    )

    make_deferred_event_due(message_id)

    reclaimed = db.start_event(message_id)

    assert reclaimed is not None

    assert reclaimed["id"] == event["id"]

    assert reclaimed["attempts"] == 1

    assert reclaimed["deferral_count"] == 1

    # A reclaimed event must receive new ownership.
    assert reclaimed["claim_token"] is not None

    assert (
        reclaimed["claim_token"]
        != original_claim_token
    )

    assert reclaimed["lease_expires_at"] is not None

    saved = read_event(message_id)

    assert saved["status"] == "processing"

    assert saved["next_attempt_at"] is None

    assert saved["deferred_reason"] is None

    assert (
        saved["claim_token"]
        == reclaimed["claim_token"]
    )


def test_due_deferred_event_discovery(message_id):

    event = db.start_event(message_id)

    assert event is not None

    db.defer_event(
        event["id"],
        reason="rpm",
        delay_seconds=3600,
        claim_token=event["claim_token"],
    )

    ids = db.list_due_deferred_message_ids(
        limit=10000,
    )

    assert message_id not in ids

    make_deferred_event_due(message_id)

    ids = db.list_due_deferred_message_ids(
        limit=10000,
    )

    assert message_id in ids


# --------------------------------------------------
# 2. Delivery protection
# --------------------------------------------------

def test_delivery_intent_can_be_reserved_only_once(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    db.begin_delivery(
        message_id,
        event["claim_token"],
    )

    saved = read_event(message_id)

    assert saved["delivery_started_at"] is not None

    with pytest.raises(db.LostEventClaim):

        db.begin_delivery(
            message_id,
            event["claim_token"],
        )


def test_ambiguous_delivery_cannot_be_reclaimed(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    db.begin_delivery(
        message_id,
        event["claim_token"],
    )

    db.fail_event(
        event["id"],
        "TimeoutError",
        claim_token=event["claim_token"],
    )

    saved = read_event(message_id)

    assert saved["status"] == "review"

    assert (
        saved["review_reason"]
        == "delivery-outcome-unknown"
    )

    assert saved["delivery_started_at"] is not None

    assert saved["claim_token"] is None

    assert saved["lease_expires_at"] is None

    # An ambiguous delivery must never be
    # automatically reclaimed.
    assert db.start_event(message_id) is None


def test_delivery_started_event_cannot_be_deferred(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    db.begin_delivery(
        message_id,
        event["claim_token"],
    )

    with pytest.raises(db.LostEventClaim):

        db.defer_event(
            event["id"],
            reason="rpm",
            delay_seconds=60,
            claim_token=event["claim_token"],
        )

    saved = read_event(message_id)

    assert saved["status"] == "processing"

    assert saved["delivery_started_at"] is not None

    # Rejected deferral must not change ownership.
    assert (
        saved["claim_token"]
        == event["claim_token"]
    )


def test_pre_delivery_failure_can_be_retried(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    original_claim_token = event["claim_token"]

    db.fail_event(
        event["id"],
        "TemporaryError",
        claim_token=original_claim_token,
    )

    saved = read_event(message_id)

    assert saved["status"] == "failed"

    assert saved["claim_token"] is None

    assert saved["lease_expires_at"] is None

    assert saved["delivery_started_at"] is None

    reclaimed = db.start_event(message_id)

    assert reclaimed is not None

    assert reclaimed["attempts"] == 2

    assert reclaimed["id"] == event["id"]

    assert reclaimed["claim_token"] is not None

    assert (
        reclaimed["claim_token"]
        != original_claim_token
    )

    assert reclaimed["lease_expires_at"] is not None


def test_attempt_exhaustion_requires_review(
    message_id,
):

    previous_claim_token = None

    for attempt in range(1, 4):

        event = db.start_event(
            message_id,
            max_attempts=3,
        )

        assert event is not None

        assert event["attempts"] == attempt

        assert event["claim_token"] is not None

        # Every processing attempt must have
        # a distinct ownership token.
        assert (
            event["claim_token"]
            != previous_claim_token
        )

        previous_claim_token = event["claim_token"]

        db.fail_event(
            event["id"],
            "TemporaryError",
            claim_token=event["claim_token"],
            max_attempts=3,
        )

    saved = read_event(message_id)

    assert saved["status"] == "review"

    assert saved["attempts"] == 3

    assert (
        saved["review_reason"]
        == "retry-budget-exhausted"
    )

    assert saved["claim_token"] is None

    assert saved["lease_expires_at"] is None

    assert db.start_event(message_id) is None


def test_completed_delivery_cannot_be_reclaimed(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    db.begin_delivery(
        message_id,
        event["claim_token"],
    )

    db.finish_event(
        event["id"],
        "processed",
        {"action": "reply"},
        claim_token=event["claim_token"],
    )

    saved = read_event(message_id)

    assert saved["status"] == "processed"

    assert saved["processed_at"] is not None

    assert saved["result"] == {"action": "reply"}

    assert saved["delivery_started_at"] is not None

    # Successful completion releases ownership.
    assert saved["claim_token"] is None

    assert saved["lease_expires_at"] is None

    assert db.start_event(message_id) is None


# --------------------------------------------------
# 3. Durable worker leases and ownership protection
# --------------------------------------------------

def test_expired_worker_cannot_begin_delivery(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    expire_event_lease(message_id)

    with pytest.raises(db.LostEventClaim):

        db.begin_delivery(
            message_id,
            event["claim_token"],
        )

    saved = read_event(message_id)

    assert saved["delivery_started_at"] is None

    assert saved["status"] == "processing"


def test_expired_worker_cannot_finish_event(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    expire_event_lease(message_id)

    with pytest.raises(db.LostEventClaim):

        db.finish_event(
            event["id"],
            "processed",
            {},
            claim_token=event["claim_token"],
        )

    saved = read_event(message_id)

    assert saved["status"] == "processing"

    assert saved["processed_at"] is None


def test_expired_worker_cannot_fail_event(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    expire_event_lease(message_id)

    with pytest.raises(db.LostEventClaim):

        db.fail_event(
            event["id"],
            "TemporaryError",
            claim_token=event["claim_token"],
        )

    saved = read_event(message_id)

    assert saved["status"] == "processing"

    assert saved["error"] is None


def test_expired_worker_cannot_defer_event(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    expire_event_lease(message_id)

    with pytest.raises(db.LostEventClaim):

        db.defer_event(
            event["id"],
            reason="rpm",
            delay_seconds=60,
            claim_token=event["claim_token"],
        )

    saved = read_event(message_id)

    assert saved["status"] == "processing"

    assert saved["deferral_count"] == 0

    assert saved["next_attempt_at"] is None


def test_unexpired_claim_cannot_be_stolen(
    message_id,
):

    event = db.start_event(message_id)

    assert event is not None

    assert event["claim_token"] is not None

    assert event["lease_expires_at"] is not None

    # Another worker must not claim an event
    # that already has an active owner.
    assert db.start_event(message_id) is None

    saved = read_event(message_id)

    assert saved["status"] == "processing"

    assert (
        saved["claim_token"]
        == event["claim_token"]
    )

    assert (
        saved["lease_expires_at"]
        == event["lease_expires_at"]
    )

    assert saved["attempts"] == 1
