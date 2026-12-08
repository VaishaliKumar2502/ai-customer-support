
from types import SimpleNamespace

import pytest

from app.ai.token_estimator import (
    estimate_input_tokens,
)


def make_context(
    messages,
    parameters=None,
):

    return SimpleNamespace(
        messages=messages,
        model_request_parameters=(
            parameters
            if parameters is not None
            else {}
        ),
    )


def test_estimation_is_positive():

    context = make_context(
        ["Hello"]
    )

    assert estimate_input_tokens(
        context
    ) > 0


def test_larger_prompt_reserves_more_tokens():

    small = make_context(
        ["Hello"]
    )

    large = make_context(
        ["Hello " * 1000]
    )

    assert (
        estimate_input_tokens(large)
        > estimate_input_tokens(small)
    )


def test_tool_definitions_increase_reservation():

    messages = [
        "Customer support request"
    ]

    without_tools = make_context(
        messages
    )

    with_tools = make_context(
        messages,
        {
            "tools": [
                {
                    "name": "lookup",
                    "description": (
                        "Retrieve product knowledge"
                    ),
                }
            ]
        },
    )

    assert (
        estimate_input_tokens(with_tools)
        > estimate_input_tokens(without_tools)
    )


def test_tool_response_increases_reservation():

    initial = make_context(
        ["Customer question"]
    )

    expanded = make_context(
        [
            "Customer question",
            "Knowledge-base result " * 1000,
        ]
    )

    assert (
        estimate_input_tokens(expanded)
        > estimate_input_tokens(initial)
    )


def test_multilingual_text_is_supported():

    context = make_context(
        [
            "Hello",
            "नमस्ते",
            "مرحبا",
            "你好",
        ]
    )

    assert estimate_input_tokens(
        context
    ) > 0


def test_larger_safety_multiplier_reserves_more():

    context = make_context(
        ["Customer email"]
    )

    normal = estimate_input_tokens(
        context,
        safety_multiplier=1.0,
    )

    conservative = estimate_input_tokens(
        context,
        safety_multiplier=2.0,
    )

    assert conservative > normal


def test_invalid_safety_multiplier():

    context = make_context(
        ["Hello"]
    )

    with pytest.raises(ValueError):

        estimate_input_tokens(
            context,
            safety_multiplier=0.5,
        )


def test_invalid_overhead():

    context = make_context(
        ["Hello"]
    )

    with pytest.raises(ValueError):

        estimate_input_tokens(
            context,
            overhead_tokens=-1,
        )


def test_overhead_is_included():

    context = make_context(
        ["Hello"]
    )

    first = estimate_input_tokens(
        context,
        overhead_tokens=0,
    )

    second = estimate_input_tokens(
        context,
        overhead_tokens=512,
    )

    assert second - first == 512
