from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app import pipeline
from app.ai.quota_controller import QuotaDeferred
from app.ai.quota_store import QuotaStorageUnavailable
from app.db import LostEventClaim, ThreadDeliveryPending

CLAIM_TOKEN = uuid4()

pytestmark = pytest.mark.asyncio

MESSAGE_ID = "test-message-id"

EVENT_ID = 100


@pytest.fixture
def mocked_pipeline(monkeypatch):

    fake_db = Mock()

    fake_db.LostEventClaim = LostEventClaim
    fake_db.ThreadDeliveryPending = ThreadDeliveryPending
    fake_db.get_pending_delivery_result.return_value = None

    fake_db.start_event.return_value = {
        "id": EVENT_ID,
        "attempts": 1,
        "deferral_count": 0,
        "claim_token": CLAIM_TOKEN,
    }

    fake_db.get_event_status.return_value = None

    fake_gmail = Mock()

    process = AsyncMock(
        return_value=(
            "skipped",
            {"reason": "test skip"},
        )
    )

    monkeypatch.setattr(
        pipeline,
        "db",
        fake_db,
    )

    monkeypatch.setattr(
        pipeline,
        "process",
        process,
    )

    return fake_db, fake_gmail, process


@pytest.mark.parametrize(
    "reason",
    [
        "rpm",
        "tpm",
        "daily-quota",
        "cooldown",
        "admission-timeout",
    ],
)
async def test_quota_error_defers_email(
    mocked_pipeline,
    reason,
):

    db, gmail, process = mocked_pipeline

    process.side_effect = QuotaDeferred(
        "primary",
        reason,
        3600,
    )

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    db.defer_event.assert_called_once()

    assert db.defer_event.call_args.kwargs["reason"] == reason

    db.fail_event.assert_not_called()

    db.finish_event.assert_not_called()

    gmail.add_label.assert_not_called()


async def test_storage_error_defers_email(
    mocked_pipeline,
):

    db, gmail, process = mocked_pipeline

    process.side_effect = QuotaStorageUnavailable("Simulated database failure")

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    db.defer_event.assert_called_once()

    db.fail_event.assert_not_called()

    gmail.add_label.assert_not_called()


@pytest.mark.parametrize(
    "status",
    [
        "deferred",
        "processing",
        "failed",
        None,
    ],
)
async def test_unclaimed_email_not_marked_processed(
    mocked_pipeline,
    status,
):

    db, gmail, process = mocked_pipeline

    db.start_event.return_value = None

    db.get_event_status.return_value = status

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    gmail.add_label.assert_not_called()

    process.assert_not_awaited()


@pytest.mark.parametrize(
    "status",
    ["processed", "skipped"],
)
async def test_completed_email_repairs_gmail_label(
    mocked_pipeline,
    status,
):

    db, gmail, process = mocked_pipeline

    db.start_event.return_value = None

    db.get_event_status.return_value = status

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    gmail.add_label.assert_called_once_with(
        MESSAGE_ID,
        pipeline.PROCESSED_LABEL,
    )

    process.assert_not_awaited()


async def test_skipped_processing_is_persisted_first(
    mocked_pipeline,
):

    db, gmail, _process = mocked_pipeline

    calls = []

    db.finish_event.side_effect = lambda *args, **kwargs: calls.append("database")

    gmail.add_label.side_effect = lambda *args: calls.append("gmail")

    await pipeline.handle_message(
        gmail,
        MESSAGE_ID,
    )

    assert calls == [
        "database",
        "gmail",
    ]

    db.fail_event.assert_not_called()

    db.defer_event.assert_not_called()


async def test_skipped_label_failure_does_not_undo_completion(
    mocked_pipeline,
):

    db, gmail, _process = mocked_pipeline

    gmail.add_label.side_effect = RuntimeError("Gmail label operation failed")

    with pytest.raises(RuntimeError):
        await pipeline.handle_message(
            gmail,
            MESSAGE_ID,
        )

    db.finish_event.assert_called_once()

    db.fail_event.assert_not_called()


async def test_normal_failure_is_not_deferred(
    mocked_pipeline,
):

    db, gmail, process = mocked_pipeline

    process.side_effect = ValueError("Programming error")

    with pytest.raises(ValueError):
        await pipeline.handle_message(
            gmail,
            MESSAGE_ID,
        )

    db.fail_event.assert_called_once()

    db.defer_event.assert_not_called()


async def test_deferral_database_failure_is_not_hidden(
    mocked_pipeline,
):

    db, gmail, process = mocked_pipeline

    process.side_effect = QuotaDeferred(
        "primary",
        "rpm",
        60,
    )

    db.defer_event.side_effect = RuntimeError("Unable to persist deferral")

    with pytest.raises(
        RuntimeError,
        match="Unable to persist deferral",
    ):
        await pipeline.handle_message(
            gmail,
            MESSAGE_ID,
        )

    gmail.add_label.assert_not_called()

    db.finish_event.assert_not_called()
