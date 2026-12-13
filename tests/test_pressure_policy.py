"""Offline tests for the independent, version-bound pressure decision path."""

from decimal import Decimal
from pathlib import Path

import pytest

from app.ai.policy_answers import APPROVED_SECTION_SHA256
from app.ai.pressure_policy import (
    explicit_post_valve_followup,
    measured_cooling_loss,
    pressure_outcome,
    stated_board_sizes,
)
from app.ai.rules import resolve_issue
from app.ai.security import reply_violation


@pytest.fixture
def policy():
    sections = {}
    for name in APPROVED_SECTION_SHA256:
        path = Path(__file__).resolve().parents[1] / "knowledge_base" / f"{name}.md"
        entries = []
        for block in path.read_text(encoding="utf-8").split("\n## ")[1:]:
            title, _, content = block.partition("\n")
            entries.append(f"## {title.strip()}\n{content.strip()}")
        sections[name] = "\n\n".join(entries)
    return sections


def followup(age, size="11 feet", order="123-1234567-1234567"):
    return (
        "I completed the valve check. It still loses 3 PSI in 24 hours. "
        + (f"Delivery was {age} days ago. " if age is not None else "")
        + (f"My board is {size}. " if size else "")
        + (f"Order {order}." if order else "")
    )


@pytest.mark.parametrize(
    "age,step",
    [
        (1, "new-board"),
        (29, "new-board"),
        (30, "new-board"),
        (31, "patch-kit"),
        (90, "patch-kit"),
    ],
)
def test_post_check_uses_application_facts_not_planner(policy, age, step):
    out = pressure_outcome(followup(age), "paddle-boards", policy, "English")
    assert out.reply is None
    assert out.issue.days_since_delivery == age
    assert out.step == step == resolve_issue(out.issue)


@pytest.mark.parametrize(
    "size", ["10'6\"", "12'6\"", "11 ft", "11 feet", "10 feet 6 inches", "12 ft 6 in"]
)
def test_recognizes_explicit_supported_sizes(size):
    assert len(stated_board_sizes(f"My board is {size}.")) == 1


def test_missing_age_requests_only_missing_information(policy):
    out = pressure_outcome(followup(None), "paddle-boards", policy, "English")
    assert out.step == "ask-details" == resolve_issue(out.issue)
    assert "how many days ago" in out.reply
    assert "order number" not in out.reply and "board size" not in out.reply
    assert reply_violation(out.reply) is None


def test_missing_order_requests_only_order(policy):
    out = pressure_outcome(followup(31, order=""), "paddle-boards", policy, "English")
    assert out.step == "ask-details" == resolve_issue(out.issue)
    assert "order number" in out.reply and "how many days ago" not in out.reply


def test_missing_size_never_proposes_shipment(policy):
    out = pressure_outcome(followup(31, size=""), "paddle-boards", policy, "English")
    assert out.reply is None and out.step is None


@pytest.mark.parametrize(
    "addition",
    [
        "It arrived 12 days ago.",
        "Order 112-1234567-1234567.",
        "My other board is 12'6\".",
    ],
)
def test_conflicting_values_hand_off_without_proposal(policy, addition):
    out = pressure_outcome(
        followup(31) + " " + addition, "paddle-boards", policy, "English"
    )
    assert out.reply is None and out.step is None
    assert out.reason_code == "post_valve_conflicting_facts"


@pytest.mark.parametrize(
    "text",
    [
        "I have not checked the valve. It still loses 4 PSI in 24 hours.",
        "I checked the valve. It still loses 2 PSI in 24 hours.",
        "If I checked the valve, would that help? It still loses 4 PSI in 24 hours.",
        "I checked the valve. It lost 4 PSI before the valve check.",
    ],
)
def test_does_not_infer_post_check_from_keywords(text):
    assert not explicit_post_valve_followup(text)


def test_support_text_cannot_supply_completed_check():
    text = "Customer (Test <test@example.com>):\nIt still loses 4 PSI in 24 hours.\n\nHarbor & Pine support (support@example.com):\nI completed the valve check."
    assert not explicit_post_valve_followup(text)


def test_wrong_section_cannot_bypass_handoff(policy):
    out = pressure_outcome(followup(31), "shipping", policy, "English")
    assert out.reply is None and out.step is None
    assert out.reason_code == "post_valve_section_mismatch"


def test_policy_revision_guard(policy):
    policy["paddle-boards"] += "\nUpdated policy."
    assert (
        pressure_outcome(followup(31), "paddle-boards", policy, "English").reason_code
        == "policy_revision_unapproved"
    )


@pytest.mark.parametrize(
    "text,value",
    [
        (
            "After a cool night the pressure decreased from 15 PSI to 13.5 PSI. Is that within the normal range?",
            "1.5",
        ),
        (
            "The pressure dropped from 15 PSI to 14 PSI overnight when the air cooled. Is this normal?",
            "1",
        ),
        (
            "After a cold night my board's pressure fell from 14 PSI to 12 PSI. Is it expected?",
            "2",
        ),
    ],
)
def test_measured_cooling_uses_decimal_and_normal_range(policy, text, value):
    assert measured_cooling_loss(text) == Decimal(value)
    out = pressure_outcome(text, "paddle-boards", policy, "English")
    assert f"{value} PSI" in out.reply
    assert "1 to 2 PSI" in out.reply and "12 to 15 PSI" in out.reply
    assert reply_violation(out.reply) is None


@pytest.mark.parametrize(
    "text",
    [
        "After a cool night the pressure decreased from 15 PSI to 12 PSI. Is that normal?",
        "After a cool night the pressure decreased from 13 PSI to 11.5 PSI. Is that normal?",
        "The pressure dropped from 15 PSI to 14 PSI. Is this normal?",
        "After a cool night the pressure decreased from 15 PSI to 14 PSI. Is that normal? I want a refund.",
        "After a cool night the pressure decreased from 15 PSI to 14 PSI. Is that normal? What about the pump?",
    ],
)
def test_normal_fast_path_does_not_guess_or_discard_mixed_request(text):
    assert measured_cooling_loss(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "My paddle is 11 feet.",
        "My board is 11.5 feet.",
        "My board is 11'6\".",
        "My board is 10'60\".",
        "My board is 10'6.5\".",
    ],
)
def test_invalid_or_unrelated_size_is_not_evidence(text):
    assert not stated_board_sizes(text)


def test_mixed_refund_and_leak_is_not_a_clarification(policy):
    out = pressure_outcome(
        followup(None) + " I want a refund.", "paddle-boards", policy, "English"
    )
    assert out.reply is None and out.step is None
    assert out.reason_code == "post_valve_mixed_handoff"
