import pytest

from app.ai.rules import (
    CUSTOMER_STEPS,
    next_step,
    resolve_issue,
)
from app.ai.schemas import Issue

ORDER = "112-4839201-5528341"


# --------------------------------------------------
# Paddle-board rules
# --------------------------------------------------


@pytest.mark.parametrize(
    "problem,valve_checked,days,expected",
    [
        pytest.param(
            "missing-accessory",
            False,
            None,
            "ship-part",
            id="missing-accessory",
        ),
        pytest.param(
            "slow-leak",
            False,
            None,
            "valve-check",
            id="valve-not-checked",
        ),
        pytest.param(
            "slow-leak",
            False,
            10,
            "valve-check",
            id="valve-check-takes-priority",
        ),
        pytest.param(
            "slow-leak",
            True,
            None,
            "ask-details",
            id="delivery-days-missing",
        ),
        pytest.param(
            "slow-leak",
            True,
            0,
            "new-board",
            id="same-day-delivery",
        ),
        pytest.param(
            "slow-leak",
            True,
            29,
            "new-board",
            id="day-29",
        ),
        pytest.param(
            "slow-leak",
            True,
            30,
            "new-board",
            id="day-30-boundary",
        ),
        pytest.param(
            "slow-leak",
            True,
            31,
            "patch-kit",
            id="day-31-boundary",
        ),
        pytest.param(
            "slow-leak",
            True,
            365,
            "patch-kit",
            id="older-board",
        ),
        pytest.param(
            "seam-split",
            False,
            None,
            "escalate",
            id="seam-split",
        ),
    ],
)
def test_paddle_board_rules(
    problem,
    valve_checked,
    days,
    expected,
):

    issue = Issue(
        product="paddle-board",
        problem=problem,
        order_number=ORDER,
        valve_checked=valve_checked,
        days_since_delivery=days,
    )

    assert next_step(issue) == expected

    assert resolve_issue(issue) == expected


# --------------------------------------------------
# Shelving rules
# --------------------------------------------------


@pytest.mark.parametrize(
    "problem,parts,expected",
    [
        pytest.param(
            "missing-hardware",
            [],
            "ship-hardware-kit",
            id="missing-hardware",
        ),
        pytest.param(
            "wrong-finish",
            [],
            "exchange",
            id="wrong-finish",
        ),
        pytest.param(
            "damaged-frame",
            [],
            "full-replacement",
            id="damaged-frame",
        ),
        pytest.param(
            "damaged-panels",
            [],
            "ask-details",
            id="no-panel-numbers",
        ),
        pytest.param(
            "damaged-panels",
            ["P1"],
            "ship-panels",
            id="one-panel",
        ),
        pytest.param(
            "damaged-panels",
            ["P1", "P2"],
            "ship-panels",
            id="two-panel-boundary",
        ),
        pytest.param(
            "damaged-panels",
            ["P1", "P2", "P3"],
            "full-replacement",
            id="three-panel-boundary",
        ),
        pytest.param(
            "damaged-panels",
            ["P1", "P2", "P3", "P4"],
            "full-replacement",
            id="four-damaged-panels",
        ),
    ],
)
def test_shelving_rules(
    problem,
    parts,
    expected,
):

    issue = Issue(
        product="shelving",
        problem=problem,
        order_number=ORDER,
        part_numbers=parts,
    )

    assert next_step(issue) == expected

    assert resolve_issue(issue) == expected


# --------------------------------------------------
# Order number requirement for company actions
# --------------------------------------------------


@pytest.mark.parametrize(
    "product,problem,extra,expected_step",
    [
        pytest.param(
            "paddle-board",
            "missing-accessory",
            {},
            "ship-part",
            id="accessory-requires-order",
        ),
        pytest.param(
            "paddle-board",
            "slow-leak",
            {
                "valve_checked": True,
                "days_since_delivery": 30,
            },
            "new-board",
            id="new-board-requires-order",
        ),
        pytest.param(
            "paddle-board",
            "slow-leak",
            {
                "valve_checked": True,
                "days_since_delivery": 31,
            },
            "patch-kit",
            id="patch-kit-requires-order",
        ),
        pytest.param(
            "shelving",
            "missing-hardware",
            {},
            "ship-hardware-kit",
            id="hardware-requires-order",
        ),
        pytest.param(
            "shelving",
            "wrong-finish",
            {},
            "exchange",
            id="exchange-requires-order",
        ),
        pytest.param(
            "shelving",
            "damaged-frame",
            {},
            "full-replacement",
            id="replacement-requires-order",
        ),
        pytest.param(
            "shelving",
            "damaged-panels",
            {"part_numbers": ["P1"]},
            "ship-panels",
            id="panels-require-order",
        ),
    ],
)
def test_company_actions_require_order(
    product,
    problem,
    extra,
    expected_step,
):

    issue = Issue(
        product=product,
        problem=problem,
        order_number=None,
        **extra,
    )

    # Identify the underlying required action.
    assert next_step(issue) == expected_step

    # But do not proceed without an order number.
    assert resolve_issue(issue) == "ask-details"


# --------------------------------------------------
# Safe customer actions without an order number
# --------------------------------------------------


@pytest.mark.parametrize(
    "problem,extra,expected",
    [
        pytest.param(
            "slow-leak",
            {"valve_checked": False},
            "valve-check",
            id="valve-check-without-order",
        ),
        pytest.param(
            "slow-leak",
            {
                "valve_checked": True,
                "days_since_delivery": None,
            },
            "ask-details",
            id="request-missing-delivery-days",
        ),
        pytest.param(
            "seam-split",
            {},
            "escalate",
            id="seam-split-without-order",
        ),
    ],
)
def test_safe_steps_without_order(
    problem,
    extra,
    expected,
):

    issue = Issue(
        product="paddle-board",
        problem=problem,
        order_number=None,
        **extra,
    )

    assert resolve_issue(issue) == expected


def test_empty_order_number_is_missing():

    issue = Issue(
        product="shelving",
        problem="missing-hardware",
        order_number="",
    )

    assert resolve_issue(issue) == "ask-details"


# --------------------------------------------------
# Unexpected product/problem combinations
# --------------------------------------------------


@pytest.mark.parametrize(
    "product,problem",
    [
        ("paddle-board", "missing-hardware"),
        ("paddle-board", "damaged-panels"),
        ("shelving", "slow-leak"),
        ("shelving", "missing-accessory"),
        ("shelving", "seam-split"),
    ],
)
def test_unexpected_issue_escalates(
    product,
    problem,
):

    issue = Issue(
        product=product,
        problem=problem,
        order_number=ORDER,
    )

    assert next_step(issue) == "escalate"

    assert resolve_issue(issue) == "escalate"


def test_customer_steps_are_restricted():

    assert CUSTOMER_STEPS == {
        "valve-check",
        "ask-details",
    }
