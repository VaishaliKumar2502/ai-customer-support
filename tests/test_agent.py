
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from pydantic_ai import ModelRetry

import app.ai.agent as agent_module


# --------------------------------------------------
# Response validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "reply",
    [
        "",
        "   ",
        "\n\t",
    ],
)
def test_empty_reply_is_rejected(reply):

    output = SimpleNamespace(
        action="reply",
        reply=reply,
    )

    with pytest.raises(
        ModelRetry,
        match="reply is empty",
    ):

        agent_module.check_reply(
            None,
            output,
        )


@pytest.mark.parametrize(
    "reply",
    [
        "I am an AI assistant.",
        "Artificial intelligence generated this.",
        "According to our knowledge base...",
        "The KNOWLEDGE BASE says this.",
    ],
)
def test_internal_details_are_rejected(reply):

    output = SimpleNamespace(
        action="reply",
        reply=reply,
    )

    with pytest.raises(ModelRetry):

        agent_module.check_reply(
            None,
            output,
        )


@pytest.mark.parametrize(
    "action,reply",
    [
        (
            "reply",
            "Your replacement hardware is compatible.",
        ),
        (
            "reply",
            "Please provide your order number.",
        ),
        (
            "escalate",
            "A colleague will review your request.",
        ),
    ],
)
def test_valid_output_is_accepted(action, reply):

    output = SimpleNamespace(
        action=action,
        reply=reply,
    )

    result = agent_module.check_reply(
        None,
        output,
    )

    assert result is output


# --------------------------------------------------
# Knowledge-base tools
# --------------------------------------------------

def test_list_sections(monkeypatch):

    expected = [
        "brand-and-tone",
        "escalation-rules",
        "shelving",
    ]

    database_mock = Mock(
        return_value=expected
    )

    monkeypatch.setattr(
        agent_module.db,
        "list_sections",
        database_mock,
    )

    result = agent_module.list_sections()

    assert result == expected

    database_mock.assert_called_once_with()


def test_get_section_formats_entries(monkeypatch):

    database_mock = Mock(
        return_value=[
            {
                "title": "Assembly",
                "content": "Face the finished side inward.",
            },
            {
                "title": "Hardware",
                "content": "Request the model code.",
            },
        ]
    )

    monkeypatch.setattr(
        agent_module.db,
        "get_section",
        database_mock,
    )

    result = agent_module.get_section(
        "shelving"
    )

    assert result == (
        "## Assembly\n"
        "Face the finished side inward."
        "\n\n"
        "## Hardware\n"
        "Request the model code."
    )

    database_mock.assert_called_once_with(
        "shelving"
    )


def test_missing_section_requests_retry(
    monkeypatch,
):

    database_mock = Mock(
        return_value=[]
    )

    monkeypatch.setattr(
        agent_module.db,
        "get_section",
        database_mock,
    )

    with pytest.raises(
        ModelRetry,
        match="There is no section",
    ):

        agent_module.get_section(
            "nonexistent-section"
        )


# --------------------------------------------------
# Deterministic order number recovery
# --------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "thread,existing_order,expected_order",
    [
        pytest.param(
            "My order number is missing. "
            "Order: 112-4839201-5528341",
            None,
            "112-4839201-5528341",
            id="recover-explicit-order",
        ),

        pytest.param(
            "Order #112-4839201-5528341",
            None,
            "112-4839201-5528341",
            id="recover-hash-order",
        ),

        pytest.param(
            "ORDER ID: 112-4839201-5528341",
            None,
            "112-4839201-5528341",
            id="case-insensitive-recovery",
        ),

        pytest.param(
            "Order 112-4839201-5528341. "
            "Order 112-4839201-5528341.",
            None,
            "112-4839201-5528341",
            id="same-order-repeated",
        ),

        pytest.param(
            "Order 112-4839201-5528341. "
            "Order 123-1234567-1234567.",
            None,
            None,
            id="ambiguous-orders",
        ),

        pytest.param(
            "My shelf is damaged.",
            None,
            None,
            id="no-order-present",
        ),

        pytest.param(
            "Reference 112-4839201-5528341",
            None,
            None,
            id="unlabelled-number-not-guessed",
        ),

        pytest.param(
            "Order: 12345",
            None,
            None,
            id="invalid-order-format",
        ),

        pytest.param(
            "Order: 112-4839201-5528341",
            "123-1234567-1234567",
            "123-1234567-1234567",
            id="preserve-existing-order",
        ),
    ],
)
async def test_order_number_recovery(
    monkeypatch,
    thread,
    existing_order,
    expected_order,
):

    issue = SimpleNamespace(
        order_number=existing_order
    )

    fake_answer = SimpleNamespace(
        issue=issue
    )

    run_mock = AsyncMock(
        return_value=fake_answer
    )

    monkeypatch.setattr(
        agent_module,
        "run_agent",
        run_mock,
    )

    result = await agent_module.write_reply(
        thread,
        "shelving",
    )

    assert (
        result.issue.order_number
        == expected_order
    )

    run_mock.assert_awaited_once_with(
        agent_module.support_agent,
        (
            "Section picked by the classifier: shelving"
            f"\n\n{thread}"
        ),
        operation="support_reply",
    )


@pytest.mark.asyncio
async def test_reply_without_product_issue(
    monkeypatch,
):

    answer = SimpleNamespace(
        issue=None
    )

    run_mock = AsyncMock(
        return_value=answer
    )

    monkeypatch.setattr(
        agent_module,
        "run_agent",
        run_mock,
    )

    result = await agent_module.write_reply(
        "What is your return policy?",
        "returns-and-warranty",
    )

    assert result.issue is None

    run_mock.assert_awaited_once()
