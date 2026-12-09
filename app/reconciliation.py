"""Recover uncertain sends using positive evidence only; never send from here."""

import logging

from app import db
from app.blocking_io import run_blocking
from app.gmail import Gmail
from app.pipeline import repair_delivery_labels

logger = logging.getLogger(__name__)


def _reconcile_one(gmail: Gmail, row: dict) -> None:
    try:
        sent_id = gmail.find_sent_reply(
            row["gmail_thread_id"],
            row["outbound_message_id"],
            row["delivery_sender"],
            row["delivery_decision"]["reply"],
        )
        if sent_id is None:
            logger.info("delivery_reconciliation_unresolved")
            return
        if db.confirm_delivery(
            row["gmail_message_id"], row["outbound_message_id"], sent_id
        ):
            logger.info("delivery_reconciled")
    # Individual failures must not invalidate the durable schedule.
    except Exception as error:  # noqa: BLE001
        logger.warning(
            "delivery_reconciliation_failed error_type=%s", type(error).__name__
        )


def _repair_one(gmail: Gmail, row: dict) -> None:
    try:
        repair_delivery_labels(gmail, row["gmail_message_id"], row["result"])
    except Exception as error:  # noqa: BLE001 - labels are independently repairable
        logger.warning(
            "delivery_label_repair_failed error_type=%s", type(error).__name__
        )


def reconcile_deliveries(gmail: Gmail) -> None:
    """Synchronous entry point for existing callers."""
    for row in db.take_due_delivery_reviews():
        _reconcile_one(gmail, row)
    for row in db.take_due_delivery_labels():
        _repair_one(gmail, row)


async def reconcile_deliveries_async(gmail: Gmail) -> None:
    """Drain only the active maintenance item, not an entire batch, on shutdown."""
    for row in await run_blocking(db.take_due_delivery_reviews):
        await run_blocking(_reconcile_one, gmail, row)
    for row in await run_blocking(db.take_due_delivery_labels):
        await run_blocking(_repair_one, gmail, row)
