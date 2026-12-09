from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app import pipeline
from app.db import LostEventClaim

pytestmark = pytest.mark.asyncio


MESSAGE_ID = "test-incoming-message"

CLAIM_TOKEN = uuid4()


@pytest.fixture
def delivery_environment(monkeypatch):

    gmail = Mock()

    gmail.address = "support@example.com"

    gmail.get_message.return_value = {
        "id": MESSAGE_ID,
        "threadId": "test-thread",
    }

    gmail.get_thread.return_value = {}

    gmail.is_escalated.return_value = False

    gmail.send_reply.return_value = {
        "id": "test-outgoing-message",
    }

    database = Mock()

    database.LostEventClaim = LostEventClaim

    database.upsert_ticket.return_value = 123

    database.start_event.return_value = {
        "id": 100,
        "attempts": 1,
        "deferral_count": 0,
        "claim_token": CLAIM_TOKEN,
    }

    decision = Mock()

    decision.action = "reply"
    decision.reply = "Thank you for contacting us."
    decision.section = "shelving"
    decision.proposed_action = None

    decision.model_dump.return_value = {
        "action": "reply",
    }

    monkeypatch.setattr(
        pipeline,
        "db",
        database,
    )

    monkeypatch.setattr(
        pipeline,
        "decide_with_deadline",
        AsyncMock(return_value=decision),
    )

    monkeypatch.setattr(
        pipeline,
        "get_headers",
        Mock(
            return_value={
                "from": "customer@example.com",
                "subject": "Product question",
            }
        ),
    )

    monkeypatch.setattr(
        pipeline,
        "get_body",
        Mock(return_value="Customer question"),
    )

    monkeypatch.setattr(
        pipeline,
        "format_thread",
        Mock(return_value="Customer question"),
    )

    monkeypatch.setattr(
        pipeline,
        "has_attachments",
        Mock(return_value=False),
    )

    monkeypatch.setattr(
        pipeline,
        "skip_reason",
        Mock(return_value=None),
    )

    return gmail, database


# --------------------------------------------------
# Delivery permission
# --------------------------------------------------


async def test_delivery_intent_saved_before_gmail_send(
    delivery_environment,
):

    gmail, database = delivery_environment

    operations = []

    database.begin_delivery.side_effect = lambda *args: operations.append("reserve")

    def send(*args):

        operations.append("send")

        return {
            "id": "outgoing",
        }

    gmail.send_reply.side_effect = send

    status, _result = await pipeline.process(
        gmail,
        MESSAGE_ID,
        CLAIM_TOKEN,
    )

    assert status == "processed"

    assert operations == [
        "reserve",
        "send",
    ]

    database.begin_delivery.assert_called_once_with(
        MESSAGE_ID,
        CLAIM_TOKEN,
    )


async def test_delivery_permission_failure_prevents_send(
    delivery_environment,
):

    gmail, database = delivery_environment

    database.begin_delivery.side_effect = RuntimeError("Database unavailable")

    with pytest.raises(
        RuntimeError,
        match="Database unavailable",
    ):
        await pipeline.process(
            gmail,
            MESSAGE_ID,
            CLAIM_TOKEN,
        )

    gmail.send_reply.assert_not_called()


async def test_ai_failure_does_not_begin_delivery(
    delivery_environment,
    monkeypatch,
):

    gmail, database = delivery_environment

    monkeypatch.setattr(
        pipeline,
        "decide_with_deadline",
        AsyncMock(side_effect=RuntimeError("AI processing failed")),
    )

    with pytest.raises(RuntimeError):
        await pipeline.process(
            gmail,
            MESSAGE_ID,
            CLAIM_TOKEN,
        )

    database.begin_delivery.assert_not_called()

    gmail.send_reply.assert_not_called()


# --------------------------------------------------
# Failure handling
# --------------------------------------------------


async def test_ambiguous_gmail_failure_is_recorded(
    delivery_environment,
):

    gmail, database = delivery_environment

    gmail.send_reply.side_effect = TimeoutError("Gmail response unavailable")

    with pytest.raises(TimeoutError):
        await pipeline.handle_message(
            gmail,
            MESSAGE_ID,
        )

    database.begin_delivery.assert_called_once_with(
        MESSAGE_ID,
        CLAIM_TOKEN,
    )

    database.fail_event.assert_called_once_with(
        100,
        "TimeoutError",
        claim_token=CLAIM_TOKEN,
        max_attempts=pipeline.MAX_ATTEMPTS,
    )

    database.finish_event.assert_not_called()

    database.defer_event.assert_not_called()

    gmail.add_label.assert_not_called()


async def test_exhausted_attempts_not_labelled_processed(
    delivery_environment,
):

    gmail, database = delivery_environment

    database.start_event.return_value = {
        "id": 100,
        "attempts": 3,
        "deferral_count": 0,
        "claim_token": CLAIM_TOKEN,
    }

    gmail.get_message.side_effect = RuntimeError("Unable to retrieve email")

    with pytest.raises(RuntimeError):
        await pipeline.handle_message(
            gmail,
            MESSAGE_ID,
        )

    database.fail_event.assert_called_once_with(
        100,
        "RuntimeError",
        claim_token=CLAIM_TOKEN,
        max_attempts=pipeline.MAX_ATTEMPTS,
    )

    gmail.add_label.assert_not_called()

    gmail.send_reply.assert_not_called()


async def test_review_event_is_not_reprocessed(
    delivery_environment,
):

    gmail, database = delivery_environment

    database.start_event.return_value = None

    database.get_event_status.return_value = "review"

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    gmail.get_message.assert_not_called()

    gmail.send_reply.assert_not_called()

    gmail.add_label.assert_not_called()


# --------------------------------------------------
# Worker ownership protection
# --------------------------------------------------


async def test_lost_claim_prevents_delivery(
    delivery_environment,
):

    gmail, database = delivery_environment

    database.begin_delivery.side_effect = LostEventClaim(
        "Email delivery permission denied"
    )

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    database.begin_delivery.assert_called_once_with(
        MESSAGE_ID,
        CLAIM_TOKEN,
    )

    gmail.send_reply.assert_not_called()

    database.fail_event.assert_not_called()

    database.defer_event.assert_not_called()

    database.finish_event.assert_not_called()

    gmail.add_label.assert_not_called()


async def test_lost_claim_during_completion_prevents_label(
    delivery_environment,
):

    gmail, database = delivery_environment

    database.finish_event.side_effect = LostEventClaim(
        "Event completion permission denied"
    )

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    gmail.send_reply.assert_called_once()

    database.finish_event.assert_called_once()

    database.fail_event.assert_not_called()

    database.defer_event.assert_not_called()

    gmail.add_label.assert_not_called()


async def test_processing_uses_claimed_message_context(delivery_environment):
    gmail, _database = delivery_environment
    await pipeline.process(gmail, MESSAGE_ID, CLAIM_TOKEN)
    pipeline.format_thread.assert_called_once_with(
        gmail.get_thread.return_value, gmail.address, through_message_id=MESSAGE_ID
    )
