from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app import pipeline
from app.db import LostEventClaim, ThreadDeliveryPending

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

    gmail.send_prepared_reply.return_value = {
        "id": "test-outgoing-message",
        "threadId": "test-thread",
    }

    database = Mock()

    database.LostEventClaim = LostEventClaim
    database.ThreadDeliveryPending = ThreadDeliveryPending
    database.get_pending_delivery_result.return_value = None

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
        "reply": decision.reply,
        "section": decision.section,
        "proposed_action": None,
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

    database.prepare_delivery.side_effect = lambda *args, **kwargs: operations.append(
        "reserve"
    )

    def send(*args):

        operations.append("send")

        return {
            "id": "outgoing",
            "threadId": "test-thread",
        }

    gmail.send_prepared_reply.side_effect = send

    status, _result = await pipeline.process(
        gmail,
        MESSAGE_ID,
        CLAIM_TOKEN,
    )

    assert status == "processed"

    assert operations == ["reserve", "send"]
    assert (
        database.prepare_delivery.call_args.kwargs["decision"]["reply"]
        == "Thank you for contacting us."
    )
    database.confirm_delivery.assert_called_once_with(
        MESSAGE_ID,
        database.prepare_delivery.call_args.kwargs["outbound_message_id"],
        "outgoing",
        claim_token=CLAIM_TOKEN,
    )

    database.prepare_delivery.assert_called_once()
    assert database.prepare_delivery.call_args.args == (MESSAGE_ID, CLAIM_TOKEN)
    assert (
        database.prepare_delivery.call_args.kwargs["outbound_message_id"]
        == (gmail.prepare_reply.call_args.kwargs["outbound_message_id"])
    )


async def test_delivery_permission_failure_prevents_send(
    delivery_environment,
):

    gmail, database = delivery_environment

    database.prepare_delivery.side_effect = RuntimeError("Database unavailable")

    with pytest.raises(
        RuntimeError,
        match="Database unavailable",
    ):
        await pipeline.process(
            gmail,
            MESSAGE_ID,
            CLAIM_TOKEN,
        )

    gmail.send_prepared_reply.assert_not_called()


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

    database.prepare_delivery.assert_not_called()

    gmail.send_prepared_reply.assert_not_called()


# --------------------------------------------------
# Failure handling
# --------------------------------------------------


async def test_ambiguous_gmail_failure_is_recorded(
    delivery_environment,
):

    gmail, database = delivery_environment

    gmail.send_prepared_reply.side_effect = TimeoutError("Gmail response unavailable")

    with pytest.raises(TimeoutError):
        await pipeline.handle_message(
            gmail,
            MESSAGE_ID,
        )

    database.prepare_delivery.assert_called_once()
    assert database.prepare_delivery.call_args.args == (MESSAGE_ID, CLAIM_TOKEN)
    assert (
        database.prepare_delivery.call_args.kwargs["outbound_message_id"]
        == (gmail.prepare_reply.call_args.kwargs["outbound_message_id"])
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

    gmail.send_prepared_reply.assert_not_called()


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

    gmail.send_prepared_reply.assert_not_called()

    gmail.add_label.assert_not_called()


# --------------------------------------------------
# Worker ownership protection
# --------------------------------------------------


async def test_lost_claim_prevents_delivery(
    delivery_environment,
):

    gmail, database = delivery_environment

    database.prepare_delivery.side_effect = LostEventClaim(
        "Email delivery permission denied"
    )

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    database.prepare_delivery.assert_called_once()
    assert database.prepare_delivery.call_args.args == (MESSAGE_ID, CLAIM_TOKEN)
    assert (
        database.prepare_delivery.call_args.kwargs["outbound_message_id"]
        == (gmail.prepare_reply.call_args.kwargs["outbound_message_id"])
    )

    gmail.send_prepared_reply.assert_not_called()

    database.fail_event.assert_not_called()

    database.defer_event.assert_not_called()

    database.finish_event.assert_not_called()

    gmail.add_label.assert_not_called()


async def test_lost_claim_during_completion_prevents_label(
    delivery_environment,
):

    gmail, database = delivery_environment

    database.confirm_delivery.side_effect = LostEventClaim(
        "Event completion permission denied"
    )

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    gmail.send_prepared_reply.assert_called_once()

    database.confirm_delivery.assert_called_once()
    database.finish_event.assert_not_called()

    database.fail_event.assert_not_called()

    database.defer_event.assert_not_called()

    gmail.add_label.assert_not_called()


async def test_processing_uses_claimed_message_context(delivery_environment):
    gmail, _database = delivery_environment
    await pipeline.process(gmail, MESSAGE_ID, CLAIM_TOKEN)
    pipeline.format_thread.assert_called_once_with(
        gmail.get_thread.return_value, gmail.address, through_message_id=MESSAGE_ID
    )


async def test_confirmed_send_is_persisted_before_labels(delivery_environment):
    gmail, database = delivery_environment
    calls = []
    database.confirm_delivery.side_effect = lambda *args, **kwargs: calls.append(
        "confirm"
    )
    gmail.add_label.side_effect = lambda *args: calls.append("label")
    await pipeline.handle_message(gmail, MESSAGE_ID)
    assert calls == ["confirm", "label"]
    database.finish_event.assert_not_called()
    database.mark_delivery_labels_applied.assert_called_once_with(MESSAGE_ID)


async def test_label_failure_after_confirmed_send_does_not_mark_failed(
    delivery_environment,
):
    gmail, database = delivery_environment
    gmail.add_label.side_effect = TimeoutError("label update failed")
    with pytest.raises(TimeoutError):
        await pipeline.handle_message(gmail, MESSAGE_ID)
    database.confirm_delivery.assert_called_once()
    database.fail_event.assert_not_called()
    database.mark_delivery_labels_applied.assert_not_called()
    gmail.send_prepared_reply.assert_called_once()


async def test_unresolved_thread_defers_without_sending(delivery_environment):
    gmail, database = delivery_environment
    database.prepare_delivery.side_effect = ThreadDeliveryPending("prior send")
    await pipeline.handle_message(gmail, MESSAGE_ID)
    database.defer_event.assert_called_once_with(
        100,
        reason="thread-delivery-pending",
        delay_seconds=300,
        claim_token=CLAIM_TOKEN,
    )
    gmail.send_prepared_reply.assert_not_called()
    database.fail_event.assert_not_called()


async def test_wrong_thread_receipt_is_not_confirmed(delivery_environment):
    gmail, database = delivery_environment
    gmail.send_prepared_reply.return_value = {"id": "sent", "threadId": "wrong"}
    with pytest.raises(ValueError, match="thread identity"):
        await pipeline.handle_message(gmail, MESSAGE_ID)
    database.confirm_delivery.assert_not_called()
    database.fail_event.assert_called_once()
    gmail.send_prepared_reply.assert_called_once()


async def test_cancelled_send_drains_before_worker_exits(delivery_environment):
    import asyncio
    import threading

    gmail, database = delivery_environment
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def send(_payload):
        started.set()
        if not release.wait(5):
            raise TimeoutError("Test failed to release send")
        finished.set()
        return {"id": "outgoing", "threadId": "test-thread"}

    gmail.send_prepared_reply.side_effect = send
    task = asyncio.create_task(pipeline.handle_message(gmail, MESSAGE_ID))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        database.prepare_delivery.assert_called_once()
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert finished.is_set()
        gmail.send_prepared_reply.assert_called_once()
        database.confirm_delivery.assert_not_called()
        database.fail_event.assert_not_called()
        gmail.add_label.assert_not_called()
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
