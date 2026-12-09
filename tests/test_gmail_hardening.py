import base64
from email import policy
from email.parser import BytesParser
from unittest.mock import Mock, call

import pytest

from app import gmail as gmail_module
from app.gmail import Gmail, GmailPaginationError, format_thread


def make_message(message_id, sender, text):
    return {
        "id": message_id,
        "threadId": "thread-1",
        "payload": {
            "headers": [
                {"name": "From", "value": sender},
                {"name": "Subject", "value": "Product question"},
                {"name": "Message-ID", "value": f"<{message_id}@example.com>"},
            ],
            "mimeType": "text/plain",
            "body": {"data": base64.urlsafe_b64encode(text.encode()).decode()},
        },
    }


@pytest.fixture
def client():
    instance = Gmail.__new__(Gmail)
    instance.users = Mock()
    return instance


def test_discovery_walks_all_pages_and_deduplicates(client):
    messages = client.users.messages.return_value
    messages.list.return_value.execute.side_effect = [
        {"messages": [{"id": "old-review"}], "nextPageToken": "second"},
        {"messages": [{"id": "old-review"}, {"id": "new"}]},
    ]
    assert client.list_new_message_ids(1) == ["old-review", "new"]
    query = "in:inbox -label:ai-processed"
    assert messages.list.call_args_list == [
        call(userId="me", q=query, maxResults=1),
        call(userId="me", q=query, maxResults=1, pageToken="second"),
    ]
    assert messages.list.return_value.execute.call_args_list == [
        call(num_retries=0),
        call(num_retries=0),
    ]


def test_empty_intermediate_page_is_not_end(client):
    client.users.messages.return_value.list.return_value.execute.side_effect = [
        {"nextPageToken": "next"},
        {"messages": [{"id": "new"}]},
    ]
    assert client.list_new_message_ids() == ["new"]


def test_repeated_page_token_fails_instead_of_looping(client):
    client.users.messages.return_value.list.return_value.execute.return_value = {
        "nextPageToken": "repeated"
    }
    with pytest.raises(GmailPaginationError):
        client.list_new_message_ids()


@pytest.mark.parametrize("size", [0, 501])
def test_invalid_page_size(client, size):
    with pytest.raises(ValueError):
        client.list_new_message_ids(size)
    client.users.messages.assert_not_called()


def test_page_failure_is_not_hidden(client):
    client.users.messages.return_value.list.return_value.execute.side_effect = [
        {"messages": [{"id": "first"}], "nextPageToken": "next"},
        TimeoutError("network"),
    ]
    with pytest.raises(TimeoutError):
        client.list_new_message_ids()


def test_exact_sender_identity_and_claimed_context():
    thread = {
        "messages": [
            make_message("one", "Support <SUPPORT@example.com>", "prior support"),
            make_message(
                "two", "support@example.com <other@example.net>", "customer text"
            ),
            make_message("three", "other@example.net", "later message"),
        ]
    }
    text = format_thread(thread, "support@example.com", through_message_id="two")
    assert "Harbor & Pine support (Support" in text
    assert "Customer (support@example.com <other@example.net>)" in text
    assert "customer text" in text
    assert "later message" not in text


def test_missing_claimed_message_fails_closed():
    thread = {"messages": [make_message("one", "customer@example.com", "hello")]}
    with pytest.raises(ValueError, match="missing"):
        format_thread(thread, "support@example.com", through_message_id="unknown")


def test_send_has_no_sdk_retry_and_targets_original_message(client):
    send = client.users.messages.return_value.send
    send.return_value.execute.return_value = {"id": "sent"}
    incoming = make_message("one", "customer@example.com", "question")
    assert client.send_reply(incoming, "answer") == {"id": "sent"}
    send.return_value.execute.assert_called_once_with(num_retries=0)
    body = send.call_args.kwargs["body"]
    message = BytesParser(policy=policy.default).parsebytes(
        base64.urlsafe_b64decode(body["raw"])
    )
    assert body["threadId"] == "thread-1"
    assert message["In-Reply-To"] == "<one@example.com>"
    assert message["To"] == "customer@example.com"


def test_send_timeout_is_not_retried(client):
    send = client.users.messages.return_value.send
    send.return_value.execute.side_effect = TimeoutError("unknown result")
    with pytest.raises(TimeoutError):
        client.send_reply(make_message("one", "customer@example.com", "q"), "a")
    send.assert_called_once()
    send.return_value.execute.assert_called_once_with(num_retries=0)


def test_transport_timeout_and_auth_replay_configuration(monkeypatch):
    raw_http = Mock()
    make_http = Mock(return_value=raw_http)
    authorized = Mock()
    authorize = Mock(return_value=authorized)
    build = Mock()
    users = build.return_value.users.return_value
    users.getProfile.return_value.execute.return_value = {
        "emailAddress": "support@example.com"
    }
    users.labels.return_value.list.return_value.execute.return_value = {
        "labels": [
            {"name": "ai-processed", "id": "processed"},
            {"name": "needs-human", "id": "escalated"},
        ]
    }
    monkeypatch.setattr(gmail_module.httplib2, "Http", make_http)
    monkeypatch.setattr(gmail_module, "AuthorizedHttp", authorize)
    monkeypatch.setattr(gmail_module, "build", build)
    client = Gmail()
    make_http.assert_called_once_with(timeout=30)
    assert authorize.call_args.kwargs == {"http": raw_http, "max_refresh_attempts": 0}
    assert build.call_args.kwargs["http"] is authorized
    assert build.call_args.kwargs["num_retries"] == 0
    client.close()
    authorized.close.assert_called_once()


def test_prepared_reply_has_durable_identity(client):
    client.address = "support@example.com"
    payload = client.prepare_reply(
        make_message("incoming", "customer@example.com", "question"),
        "approved answer",
        outbound_message_id="<outbound@example.com>",
    )
    message = BytesParser(policy=policy.default).parsebytes(
        base64.urlsafe_b64decode(payload["raw"])
    )
    assert message["Message-ID"] == "<outbound@example.com>"
    assert message["From"] == client.address
    client.users.messages.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        "match",
        "missing",
        "duplicate",
        "wrong_sender",
        "wrong_body",
        "not_sent",
        "wrong_thread",
    ],
)
def test_reconciliation_requires_unique_positive_evidence(client, case):
    client.address = "support@example.com"
    message = make_message("outbound", client.address, "approved answer")
    message["labelIds"] = ["SENT"]
    messages = [message]
    if case == "missing":
        messages = []
    elif case == "duplicate":
        messages = [message, {**message, "id": "duplicate"}]
    elif case == "wrong_sender":
        message["payload"]["headers"][0]["value"] = "other@example.com"
    elif case == "wrong_body":
        message["payload"]["body"]["data"] = base64.urlsafe_b64encode(
            b"other answer"
        ).decode()
    elif case == "not_sent":
        message["labelIds"] = ["INBOX"]
    elif case == "wrong_thread":
        message["threadId"] = "other"
    client.get_thread = Mock(return_value={"messages": messages})
    assert client.find_sent_reply(
        "thread-1", "<outbound@example.com>", client.address, "approved answer"
    ) == ("outbound" if case == "match" else None)
    client.users.messages.assert_not_called()


def test_expected_account_mismatch_closes_before_label_changes(monkeypatch):
    transport = Mock()
    build = Mock()
    users = build.return_value.users.return_value
    users.getProfile.return_value.execute.return_value = {
        "emailAddress": "wrong@example.com"
    }
    monkeypatch.setattr(gmail_module.httplib2, "Http", Mock())
    monkeypatch.setattr(gmail_module, "AuthorizedHttp", Mock(return_value=transport))
    monkeypatch.setattr(gmail_module, "build", build)
    with pytest.raises(ValueError, match="Unexpected Gmail account"):
        Gmail(expected_address="support@example.com")
    users.labels.assert_not_called()
    transport.close.assert_called_once()
