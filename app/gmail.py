import base64
from email.message import EmailMessage
from email.utils import parseaddr

import httplib2
from google.oauth2.credentials import Credentials
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import build

from app.config import settings

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
PROCESSED_LABEL = "ai-processed"
ESCALATED_LABEL = "needs-human"
GMAIL_SOCKET_TIMEOUT_SECONDS = 30


class GmailPaginationError(RuntimeError):
    """Gmail returned a repeated page token."""


class Gmail:
    def __init__(self, *, expected_address: str | None = None) -> None:
        creds = Credentials(
            token=None,
            refresh_token=settings.google_refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            scopes=SCOPES,
        )
        # Socket timeout, not a total deadline for the complete operation.
        # Disable authorization-triggered replay of a request after a 401.
        self.http = AuthorizedHttp(
            creds,
            http=httplib2.Http(timeout=GMAIL_SOCKET_TIMEOUT_SECONDS),
            max_refresh_attempts=0,
        )
        try:
            self.service = build(
                "gmail", "v1", http=self.http, cache_discovery=False, num_retries=0
            )
            self.users = self.service.users()
            self.address = self.users.getProfile(userId="me").execute(num_retries=0)[
                "emailAddress"
            ]
            if (
                expected_address is not None
                and self.address.casefold() != expected_address.casefold()
            ):
                raise ValueError("Unexpected Gmail account; refusing to modify labels")
            self.label_ids = self._ensure_labels()
        except Exception:  # noqa: BLE001
            self.close()
            raise

    def close(self) -> None:
        self.http.close()

    def _ensure_labels(self) -> dict[str, str]:
        labels = (
            self.users.labels()
            .list(userId="me")
            .execute(num_retries=0)
            .get("labels", [])
        )
        ids = {label["name"]: label["id"] for label in labels}
        for name in (PROCESSED_LABEL, ESCALATED_LABEL):
            if name not in ids:
                label = (
                    self.users.labels()
                    .create(userId="me", body={"name": name})
                    .execute(num_retries=0)
                )
                ids[name] = label["id"]
        return ids

    def list_new_message_ids(self, max_results: int = 100) -> list[str]:
        """Discover every page before processing; max_results is the page size."""
        if not 1 <= max_results <= 500:
            raise ValueError("Gmail page size must be between 1 and 500")

        message_ids: dict[str, None] = {}
        seen_tokens: set[str] = set()
        page_token = None
        while True:
            params = {
                "userId": "me",
                "q": f"in:inbox -label:{PROCESSED_LABEL}",
                "maxResults": max_results,
            }
            if page_token is not None:
                params["pageToken"] = page_token
            response = self.users.messages().list(**params).execute(num_retries=0)
            for message in response.get("messages", []):
                message_ids[message["id"]] = None
            page_token = response.get("nextPageToken")
            if not page_token:
                return list(message_ids)
            if page_token in seen_tokens:
                raise GmailPaginationError("Gmail repeated a pagination token")
            seen_tokens.add(page_token)

    def get_message(self, message_id: str) -> dict:
        return (
            self.users.messages()
            .get(userId="me", id=message_id, format="full")
            .execute(num_retries=0)
        )

    def get_thread(self, thread_id: str) -> dict:
        return (
            self.users.threads()
            .get(userId="me", id=thread_id, format="full")
            .execute(num_retries=0)
        )

    def add_label(self, message_id: str, name: str) -> None:
        self.users.messages().modify(
            userId="me", id=message_id, body={"addLabelIds": [self.label_ids[name]]}
        ).execute(num_retries=0)

    def is_escalated(self, thread: dict) -> bool:
        label_id = self.label_ids[ESCALATED_LABEL]
        return any(label_id in m.get("labelIds", []) for m in thread["messages"])

    def prepare_reply(
        self, message: dict, body: str, *, outbound_message_id: str | None = None
    ) -> dict:
        headers = get_headers(message)
        subject = headers.get("subject", "")
        reply = EmailMessage()
        reply["To"] = headers.get("reply-to") or headers["from"]
        reply["Subject"] = (
            subject if subject.lower().startswith("re:") else f"Re: {subject}"
        )
        reply["In-Reply-To"] = headers["message-id"]
        reply["References"] = (
            f"{headers.get('references', '')} {headers['message-id']}".strip()
        )
        if outbound_message_id is not None:
            reply["Message-ID"] = outbound_message_id
            reply["From"] = self.address
        reply.set_content(body)
        raw = base64.urlsafe_b64encode(reply.as_bytes()).decode()
        return {"raw": raw, "threadId": message["threadId"]}

    def send_prepared_reply(self, payload: dict) -> dict:
        return (
            self.users.messages().send(userId="me", body=payload).execute(num_retries=0)
        )

    def send_reply(self, message: dict, body: str) -> dict:
        return self.send_prepared_reply(self.prepare_reply(message, body))

    def find_sent_reply(
        self, thread_id: str, outbound_message_id: str, sender: str, body: str
    ) -> str | None:
        """Find one matching sent message; missing or ambiguous evidence is not proof of failure."""
        if self.address.casefold() != sender.casefold():
            raise ValueError("Delivery belongs to a different Gmail account")
        matches = [
            message
            for message in self.get_thread(thread_id)["messages"]
            if get_headers(message).get("message-id", "").strip() == outbound_message_id
        ]
        if len(matches) != 1:
            return None
        message = matches[0]
        if message.get("threadId") != thread_id or "SENT" not in message.get(
            "labelIds", []
        ):
            return None
        if (
            parseaddr(get_headers(message).get("from", ""))[1].casefold()
            != sender.casefold()
        ):
            return None
        if get_body(message).replace("\r\n", "\n").rstrip("\n") != body.replace(
            "\r\n", "\n"
        ).rstrip("\n"):
            return None
        return message.get("id") or None


def get_headers(message: dict) -> dict[str, str]:
    return {
        h["name"].lower(): h["value"] for h in message["payload"].get("headers", [])
    }


def get_body(message: dict) -> str:
    def find_text(part: dict) -> str:
        data = part.get("body", {}).get("data")
        if part.get("mimeType") == "text/plain" and data:
            return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode(
                "utf-8", errors="replace"
            )
        for child in part.get("parts", []):
            if text := find_text(child):
                return text
        return ""

    return find_text(message["payload"]) or message.get("snippet", "")


def has_attachments(message: dict) -> bool:
    def walk(part: dict) -> bool:
        return bool(part.get("filename")) or any(walk(p) for p in part.get("parts", []))

    return walk(message["payload"])


def strip_quoted(text: str) -> str:
    """Drop the quoted earlier messages that mail clients add below a reply."""
    lines = []
    for line in text.splitlines():
        if line.startswith("On ") and line.rstrip().endswith("wrote:"):
            break
        if not line.startswith(">"):
            lines.append(line)
    return "\n".join(lines).strip()


def format_thread(
    thread: dict, own_address: str, *, through_message_id: str | None = None
) -> str:
    """Render chronological context, stopping at the claimed incoming message."""
    messages = thread["messages"]
    if through_message_id is not None:
        for index, message in enumerate(messages):
            if message.get("id") == through_message_id:
                messages = messages[: index + 1]
                break
        else:
            raise ValueError(
                "Claimed incoming message is missing from its Gmail thread"
            )
    if not messages:
        raise ValueError("Gmail thread has no messages")
    first = get_headers(messages[0])
    parts = [f"Subject: {first.get('subject', '')}"]
    for message in messages:
        sender = get_headers(message).get("from", "")
        role = (
            "Harbor & Pine support"
            if parseaddr(sender)[1].casefold() == own_address.casefold()
            else "Customer"
        )
        parts.append(f"{role} ({sender}):\n{strip_quoted(get_body(message))}")
    return "\n\n".join(parts)
