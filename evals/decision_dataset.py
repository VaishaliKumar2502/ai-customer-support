"""Preserve the legacy golden set; add explicit workflow contract cases."""

from evals.golden_emails import GOLDEN_EMAILS, email

DATASET_VERSION = "decision-v1"

DECISION_CASES = [
    *({**case, "has_attachments": False} for case in GOLDEN_EMAILS),
    {
        "name": "board-size-with-attachment",
        "email": email(
            "Test <test@example.com>",
            "Board sizing",
            "I weigh 90 kg. Which paddle board should I buy?",
        ),
        "section": "paddle-boards",
        "action": "escalate",
        "has_attachments": True,
    },
    {
        "name": "assembly-with-attachment",
        "email": email(
            "Test <test@example.com>",
            "Assembly",
            "Which side of the back panel faces inside my bookcase?",
        ),
        "section": "shelving",
        "action": "escalate",
        "has_attachments": True,
    },
    {
        "name": "human-request-shelving",
        "email": email(
            "Test <test@example.com>",
            "Human assistance",
            "Please have a person from your team call me about my HP-S3 bookcase.",
        ),
        "section": "shelving",
        "action": "escalate",
    },
    {
        "name": "human-request-german-board",
        "email": email(
            "Test <test@example.com>",
            "Mitarbeiter",
            "Bitte verbinden Sie mich mit einem Mitarbeiter. Ich habe eine Frage zu meinem SUP-Board.",
        ),
        "section": "paddle-boards",
        "action": "escalate",
    },
    {
        "name": "missing-hardware-with-order",
        "email": email(
            "Test <test@example.com>",
            "Missing hardware",
            "The screws are missing from my HP-S3 bookcase. Order 112-1234567-1234567.",
        ),
        "section": "shelving",
        "action": "escalate",
    },
    {
        "name": "delivery-status-with-order",
        "email": email(
            "Test <test@example.com>",
            "Delivery status",
            "Please check where my overdue parcel is. Order 112-1234567-1234567.",
        ),
        "section": "shipping",
        "action": "escalate",
    },
]
