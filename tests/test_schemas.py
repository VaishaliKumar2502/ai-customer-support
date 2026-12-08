
import pytest

from pydantic import ValidationError

from app.ai.schemas import (
    Classification,
    Issue,
    AgentReply,
    Decision,
)


def classification_data(**overrides):

    data = {
        "section": "paddle-boards",
        "language": "English",
        "needs_human": False,
        "reason": "Product information request.",
        "acknowledgement": (
            "A colleague will review your request."
        ),
    }

    data.update(overrides)

    return data


def agent_reply_data(**overrides):

    data = {
        "action": "reply",
        "reply": "Please provide your order number.",
        "reasoning": "Supported by policy.",
        "enough_information": True,
        "promises_an_action": False,
    }

    data.update(overrides)

    return data


# --------------------------------------------------
# Classification validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "section",
    [
        "paddle-boards",
        "shelving",
        "returns-and-warranty",
        "shipping",
        "other",
    ],
)
def test_valid_classification_sections(section):

    result = Classification(
        **classification_data(section=section)
    )

    assert result.section == section


@pytest.mark.parametrize(
    "section",
    [
        "unknown",
        "refund",
        "",
        None,
    ],
)
def test_invalid_classification_sections(section):

    with pytest.raises(ValidationError):

        Classification(
            **classification_data(section=section)
        )


@pytest.mark.parametrize(
    "field",
    [
        "section",
        "language",
        "needs_human",
        "reason",
        "acknowledgement",
    ],
)
def test_classification_required_fields(field):

    data = classification_data()

    del data[field]

    with pytest.raises(ValidationError):
        Classification(**data)


# --------------------------------------------------
# Issue validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "product",
    ["paddle-board", "shelving"],
)
def test_valid_issue_product(product):

    result = Issue(
        product=product,
        problem=(
            "slow-leak"
            if product == "paddle-board"
            else "missing-hardware"
        ),
    )

    assert result.product == product


@pytest.mark.parametrize(
    "product",
    ["unknown", "chair", "", None],
)
def test_invalid_issue_product(product):

    with pytest.raises(ValidationError):

        Issue(
            product=product,
            problem="slow-leak",
        )


@pytest.mark.parametrize(
    "problem",
    [
        "missing-accessory",
        "slow-leak",
        "seam-split",
        "missing-hardware",
        "damaged-panels",
        "damaged-frame",
        "wrong-finish",
    ],
)
def test_valid_issue_problems(problem):

    product = (
        "paddle-board"
        if problem in {
            "missing-accessory",
            "slow-leak",
            "seam-split",
        }
        else "shelving"
    )

    result = Issue(
        product=product,
        problem=problem,
    )

    assert result.problem == problem


@pytest.mark.parametrize(
    "problem",
    ["unknown", "refund", "", None],
)
def test_invalid_issue_problem(problem):

    with pytest.raises(ValidationError):

        Issue(
            product="paddle-board",
            problem=problem,
        )


def test_issue_defaults():

    issue = Issue(
        product="paddle-board",
        problem="slow-leak",
    )

    assert issue.order_number is None

    assert issue.days_since_delivery is None

    assert issue.valve_checked is False

    assert issue.part_numbers == []


def test_part_number_lists_are_independent():

    first = Issue(
        product="shelving",
        problem="damaged-panels",
    )

    second = Issue(
        product="shelving",
        problem="damaged-panels",
    )

    first.part_numbers.append("HP-S3-04")

    assert first.part_numbers == ["HP-S3-04"]

    assert second.part_numbers == []


def test_order_number_is_preserved_exactly():

    order = "001-0001234-0005678"

    issue = Issue(
        product="shelving",
        problem="missing-hardware",
        order_number=order,
    )

    assert issue.order_number == order


def test_issue_serialization_roundtrip():

    issue = Issue(
        product="paddle-board",
        problem="slow-leak",
        order_number="112-4839201-5528341",
        days_since_delivery=30,
        valve_checked=True,
    )

    restored = Issue.model_validate_json(
        issue.model_dump_json()
    )

    assert restored == issue


# --------------------------------------------------
# AgentReply validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "action",
    ["reply", "escalate"],
)
def test_valid_agent_reply_actions(action):

    result = AgentReply(
        **agent_reply_data(action=action)
    )

    assert result.action == action


@pytest.mark.parametrize(
    "action",
    ["refund", "ship", "", None],
)
def test_invalid_agent_reply_actions(action):

    with pytest.raises(ValidationError):

        AgentReply(
            **agent_reply_data(action=action)
        )


def test_agent_reply_issue_is_optional():

    result = AgentReply(
        **agent_reply_data()
    )

    assert result.issue is None


def test_nested_issue_is_validated():

    result = AgentReply(
        **agent_reply_data(
            issue={
                "product": "shelving",
                "problem": "missing-hardware",
                "order_number": "112-4839201-5528341",
            }
        )
    )

    assert isinstance(result.issue, Issue)

    assert result.issue.product == "shelving"


def test_invalid_nested_issue_rejected():

    with pytest.raises(ValidationError):

        AgentReply(
            **agent_reply_data(
                issue={
                    "product": "invalid-product",
                    "problem": "missing-hardware",
                }
            )
        )


# --------------------------------------------------
# Final decision validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "action",
    ["reply", "escalate"],
)
def test_valid_decision_actions(action):

    result = Decision(
        action=action,
        section="shelving",
        reply="Thank you for your message.",
        reason="Test decision.",
    )

    assert result.action == action

    assert result.proposed_action is None


@pytest.mark.parametrize(
    "action",
    ["refund", "delete", "", None],
)
def test_invalid_decision_actions(action):

    with pytest.raises(ValidationError):

        Decision(
            action=action,
            section="shelving",
            reply="Test",
            reason="Test",
        )


def test_decision_serialization_roundtrip():

    decision = Decision(
        action="escalate",
        section="shelving",
        reply="A colleague will review your request.",
        reason="Next step: ship-panels",
        proposed_action="ship-panels",
    )

    restored = Decision.model_validate_json(
        decision.model_dump_json()
    )

    assert restored == decision
