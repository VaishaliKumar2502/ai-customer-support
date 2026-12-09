import base64
from email.message import EmailMessage
from unittest.mock import Mock

import pytest

from app.gmail import Gmail
from app.sandbox_smoke import (
    SandboxGmail,
    SimulatedLostReceipt,
    validate_sandbox_payload,
)

ACCOUNT = "support@example.com"
RECIPIENT = "tester@example.net"


def payload(to=RECIPIENT, subject="Re: [AI-SANDBOX] case-1", cc=None):
    message = EmailMessage()
    message["From"] = ACCOUNT
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = "<case@example.com>"
    if cc:
        message["Cc"] = cc
    message.set_content("Synthetic reply")
    return {
        "threadId": "thread",
        "raw": base64.urlsafe_b64encode(message.as_bytes()).decode(),
    }


def test_accept_expected_sandbox_payload():
    validate_sandbox_payload(payload(), ACCOUNT, RECIPIENT, "thread")


@pytest.mark.parametrize(
    "message",
    [
        payload(to="customer@example.net"),
        payload(to=f"{RECIPIENT}, customer@example.net"),
        payload(cc="customer@example.net"),
        payload(subject="Real customer email"),
        {**payload(), "threadId": "another-thread"},
    ],
)
def test_reject_unsafe_payload(message):
    with pytest.raises(ValueError):
        validate_sandbox_payload(message, ACCOUNT, RECIPIENT, "thread")


def test_lost_receipt_is_injected_after_one_real_send_call(monkeypatch):
    send = Mock(return_value={"id": "outgoing", "threadId": "thread"})
    monkeypatch.setattr(Gmail, "send_prepared_reply", send)
    gmail = object.__new__(SandboxGmail)
    gmail.address = ACCOUNT
    gmail.recipient = RECIPIENT
    gmail.mode = "lost-receipt"
    gmail.thread_id = "thread"
    gmail.send_attempted = False
    with pytest.raises(SimulatedLostReceipt):
        gmail.send_prepared_reply(payload())
    with pytest.raises(RuntimeError):
        gmail.send_prepared_reply(payload())
    send.assert_called_once()


def test_reconciliation_mode_never_sends(monkeypatch):
    send = Mock()
    monkeypatch.setattr(Gmail, "send_prepared_reply", send)
    gmail = object.__new__(SandboxGmail)
    gmail.mode = "reconcile"
    with pytest.raises(RuntimeError):
        gmail.send_prepared_reply(payload())
    send.assert_not_called()
