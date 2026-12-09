"""Recover uncertain sends using positive evidence only; never send from here."""

import logging

from app import db
from app.gmail import Gmail
from app.pipeline import repair_delivery_labels

logger = logging.getLogger(__name__)


def reconcile_deliveries(gmail: Gmail) -> None:
    for row in db.take_due_delivery_reviews():
        try:
            sent_id = gmail.find_sent_reply(
                row["gmail_thread_id"],
                row["outbound_message_id"],
                row["delivery_sender"],
                row["delivery_decision"]["reply"],
            )
            if sent_id is None:
                logger.info("delivery_reconciliation_unresolved")
                continue
            if db.confirm_delivery(
                row["gmail_message_id"], row["outbound_message_id"], sent_id
            ):
                logger.info("delivery_reconciled")
        # Isolate individual reconciliation failures; the scheduled review stays durable.
        except Exception as error:  # noqa: BLE001
            logger.warning(
                "delivery_reconciliation_failed error_type=%s", type(error).__name__
            )

    for row in db.take_due_delivery_labels():
        try:
            repair_delivery_labels(gmail, row["gmail_message_id"], row["result"])
        # Labels are idempotent and can be repaired independently of sending.
        except Exception as error:  # noqa: BLE001
            logger.warning(
                "delivery_label_repair_failed error_type=%s", type(error).__name__
            )
