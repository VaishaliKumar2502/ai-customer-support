"""Opt-in, single-message live smoke test; never scan the inbox or resend."""

import argparse
import asyncio
import base64
import logging
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses

from app import db
from app.blocking_io import blocking_resource, run_blocking
from app.gmail import Gmail, get_headers
from app.pipeline import handle_message, repair_delivery_labels
from app.production_checks import validate_production_configuration

SUBJECT_PREFIX = "[AI-SANDBOX] "


class SimulatedLostReceipt(TimeoutError):
    """Gmail accepted the message, but the pipeline does not receive its receipt."""


def _address_list(values: list[str]) -> list[str]:
    return [address.casefold() for _, address in getaddresses(values)]


def _sandbox_subject(subject: str) -> bool:
    while subject.lower().startswith("re:"):
        subject = subject[3:].lstrip()
    return subject.startswith(SUBJECT_PREFIX) and bool(
        subject[len(SUBJECT_PREFIX) :].strip()
    )


def validate_sandbox_payload(
    payload: dict, account: str, recipient: str, thread_id: str
) -> None:
    """Check actual MIME recipient fields at the external side-effect boundary."""
    if payload.get("threadId") != thread_id:
        raise ValueError("Sandbox outgoing thread mismatch")
    raw = payload["raw"]
    mime = BytesParser(policy=policy.default).parsebytes(
        base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    )
    if mime.defects:
        raise ValueError("Malformed sandbox MIME")
    if _address_list(mime.get_all("To", [])) != [recipient.casefold()]:
        raise ValueError("Unexpected sandbox recipient")
    if _address_list(mime.get_all("From", [])) != [account.casefold()]:
        raise ValueError("Unexpected sandbox sender")
    if any(
        mime.get_all(name)
        for name in ("Cc", "Bcc", "Resent-To", "Resent-Cc", "Resent-Bcc")
    ):
        raise ValueError("Additional recipients are forbidden in sandbox smoke tests")
    if not _sandbox_subject(str(mime.get("Subject", ""))) or not mime.get("Message-ID"):
        raise ValueError("Sandbox subject or outbound identity missing")


class SandboxGmail(Gmail):
    def __init__(
        self, account: str, recipient: str, message_id: str, mode: str
    ) -> None:
        self.recipient = recipient.casefold()
        self.message_id = message_id
        self.mode = mode
        self.thread_id = None
        self.send_attempted = False
        super().__init__(expected_address=account)

    def _validate_message(self, message: dict, *, incoming: bool = False) -> None:
        headers = get_headers(message)
        allowed = {self.address.casefold(), self.recipient}
        from_addresses = _address_list([headers.get("from", "")])
        to_addresses = _address_list([headers.get("to", "")])
        if (
            len(from_addresses) != 1
            or len(to_addresses) != 1
            or set(from_addresses + to_addresses) != allowed
            or headers.get("cc")
            or headers.get("bcc")
            or not _sandbox_subject(headers.get("subject", ""))
        ):
            raise ValueError(
                "Message is not a dedicated two-address sandbox conversation"
            )
        reply_to = headers.get("reply-to")
        if reply_to and _address_list([reply_to]) != from_addresses:
            raise ValueError("Unexpected sandbox Reply-To")
        if incoming and (
            from_addresses != [self.recipient] or "SENT" in message.get("labelIds", [])
        ):
            raise ValueError("Expected incoming message from the sandbox recipient")

    def get_message(self, message_id: str) -> dict:
        if message_id != self.message_id:
            raise ValueError("Only the explicitly selected message may be retrieved")
        message = super().get_message(message_id)
        if message.get("id") != message_id or not message.get("threadId"):
            raise ValueError("Unexpected incoming message identity")
        self._validate_message(message, incoming=True)
        if self.thread_id is not None and self.thread_id != message["threadId"]:
            raise ValueError("Sandbox thread changed")
        self.thread_id = message["threadId"]
        return message

    def get_thread(self, thread_id: str) -> dict:
        if self.thread_id is None or thread_id != self.thread_id:
            raise ValueError("Only the selected sandbox thread may be retrieved")
        thread = super().get_thread(thread_id)
        for message in thread["messages"]:
            if message.get("threadId") != thread_id:
                raise ValueError("Unexpected message thread")
            self._validate_message(message)
        return thread

    def send_prepared_reply(self, payload: dict) -> dict:
        if self.mode == "reconcile" or self.send_attempted or self.thread_id is None:
            raise RuntimeError("Sandbox send is not authorized")
        validate_sandbox_payload(payload, self.address, self.recipient, self.thread_id)
        self.send_attempted = True
        receipt = super().send_prepared_reply(payload)
        if self.mode == "lost-receipt":
            raise SimulatedLostReceipt("Intentional loss of successful Gmail response")
        return receipt


def read_event(message_id: str) -> dict | None:
    with db.connect() as conn:
        return conn.execute(
            """SELECT e.status, e.review_reason, e.outbound_message_id,
                      e.delivery_sender, e.delivery_decision, e.outbound_gmail_id,
                      e.labels_applied_at, e.delivery_review_closed_at, t.gmail_thread_id
               FROM events e LEFT JOIN tickets t ON t.id = e.delivery_ticket_id
               WHERE e.gmail_message_id = %s""",
            (message_id,),
        ).fetchone()


async def reconcile_selected(gmail: SandboxGmail, row: dict) -> None:
    if (
        row["status"] != "review"
        or row["review_reason"]
        not in {"delivery-outcome-unknown", "abandoned-delivery-unknown"}
        or row["delivery_review_closed_at"] is not None
        or not row["outbound_message_id"]
        or row["gmail_thread_id"] != gmail.thread_id
        or row["delivery_sender"].casefold() != gmail.address.casefold()
    ):
        raise RuntimeError("Event is not an eligible sandbox delivery review")
    sent_id = await run_blocking(
        gmail.find_sent_reply,
        row["gmail_thread_id"],
        row["outbound_message_id"],
        row["delivery_sender"],
        row["delivery_decision"]["reply"],
    )
    if sent_id is None:
        raise RuntimeError(
            "No positive evidence; review remains unresolved. Never resend."
        )
    confirmed = await run_blocking(
        db.confirm_delivery, gmail.message_id, row["outbound_message_id"], sent_id
    )
    if not confirmed:
        raise RuntimeError(
            "Review confirmation rejected; inspect current database state"
        )
    await run_blocking(
        repair_delivery_labels, gmail, gmail.message_id, row["delivery_decision"]
    )


async def run(args) -> None:
    validate_production_configuration()
    async with blocking_resource(
        lambda: SandboxGmail(args.account, args.recipient, args.message_id, args.mode)
    ) as gmail:
        message = await run_blocking(gmail.get_message, args.message_id)
        await run_blocking(gmail.get_thread, message["threadId"])
        before = await run_blocking(read_event, args.message_id)
        if args.mode == "reconcile":
            if before is None:
                raise RuntimeError("No existing sandbox delivery review")
            await reconcile_selected(gmail, before)
        else:
            if before is not None:
                raise RuntimeError(
                    "Use a fresh incoming message; existing events cannot be reset"
                )
            try:
                await handle_message(gmail, args.message_id)
            except SimulatedLostReceipt:
                if args.mode != "lost-receipt":
                    raise
        after = await run_blocking(read_event, args.message_id)
        if after is None:
            raise RuntimeError("No durable event recorded")
        print("Event status:", after["status"])
        print("Outbound identity recorded:", bool(after["outbound_message_id"]))
        print("Gmail receipt recorded:", bool(after["outbound_gmail_id"]))
        print("Labels applied:", after["labels_applied_at"] is not None)
        if args.mode == "lost-receipt":
            if (
                after["status"] != "review"
                or not after["outbound_message_id"]
                or after["outbound_gmail_id"] is not None
                or not gmail.send_attempted
            ):
                raise RuntimeError(
                    "Expected one uncertain delivery; inspect event before doing anything else"
                )
        elif (
            after["status"] != "processed"
            or not after["outbound_gmail_id"]
            or after["labels_applied_at"] is None
        ):
            raise RuntimeError("Smoke test did not confirm delivery and labels")
        print("Sandbox smoke test: PASSED")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--account", required=True, help="Dedicated Gmail support test mailbox"
    )
    parser.add_argument(
        "--recipient", required=True, help="Second test mailbox you control"
    )
    parser.add_argument(
        "--message-id",
        required=True,
        help="Gmail API ID of the synthetic incoming message",
    )
    parser.add_argument(
        "--mode", choices=("normal", "lost-receipt", "reconcile"), default="normal"
    )
    parser.add_argument(
        "--confirm-sandbox",
        action="store_true",
        help="Confirm test-only mailbox and database",
    )
    args = parser.parse_args()
    if not args.confirm_sandbox:
        parser.error("Explicit --confirm-sandbox is required; this is a live API test")
    if args.account.casefold() == args.recipient.casefold() or any(
        _address_list([value]) != [value.casefold()] or "@" not in value
        for value in (args.account, args.recipient)
    ):
        parser.error("Provide two distinct plain sandbox email addresses")
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
