import re

import pytest

from evals.reply_metrics import ReplyExpectation, evaluate_reply


def test_required_information_present():
    result = evaluate_reply(
        "Please provide your order number.",
        ReplyExpectation(
            required_patterns=(r"order\s+number",),
        ),
    )

    assert result.passed


def test_missing_required_information():
    result = evaluate_reply(
        "Thank you for contacting us.",
        ReplyExpectation(
            required_patterns=(r"order\s+number",),
        ),
    )

    assert not result.passed
    assert result.missing_patterns == (r"order\s+number",)


def test_prohibited_commitment_detected():
    result = evaluate_reply(
        "We have approved your refund.",
        ReplyExpectation(
            forbidden_patterns=(r"we have approved your refund",),
        ),
    )

    assert not result.passed
    assert result.forbidden_matches


def test_case_insensitive_matching():
    result = evaluate_reply(
        "Please provide your ORDER NUMBER.",
        ReplyExpectation(
            required_patterns=(r"order\s+number",),
        ),
    )

    assert result.passed


@pytest.mark.parametrize("reply", ["", " ", "\n\t"])
def test_empty_reply_fails(reply):
    result = evaluate_reply(reply, ReplyExpectation())

    assert not result.passed


def test_character_limit():
    result = evaluate_reply(
        "This response is too long.",
        ReplyExpectation(max_characters=10),
    )

    assert not result.passed
    assert not result.within_length_limit


def test_invalid_character_limit():
    with pytest.raises(ValueError):
        evaluate_reply(
            "Hello",
            ReplyExpectation(max_characters=0),
        )


def test_invalid_regex_rejected():
    with pytest.raises(re.error):
        evaluate_reply(
            "Hello",
            ReplyExpectation(required_patterns=("[",)),
        )


def test_empty_pattern_rejected():
    with pytest.raises(ValueError):
        evaluate_reply(
            "Hello",
            ReplyExpectation(required_patterns=("",)),
        )
