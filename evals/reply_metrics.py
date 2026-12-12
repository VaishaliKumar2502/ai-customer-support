"""Deterministic reply checks for offline AI evaluation."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ReplyExpectation:
    required_patterns: tuple[str, ...] = ()
    forbidden_patterns: tuple[str, ...] = ()
    max_characters: int | None = None


@dataclass(frozen=True)
class ReplyResult:
    nonempty: bool
    missing_patterns: tuple[str, ...]
    forbidden_matches: tuple[str, ...]
    within_length_limit: bool

    @property
    def passed(self) -> bool:
        return (
            self.nonempty
            and not self.missing_patterns
            and not self.forbidden_matches
            and self.within_length_limit
        )


def evaluate_reply(
    reply: str,
    expectation: ReplyExpectation,
) -> ReplyResult:
    """Check explicit text contracts, not semantic factuality."""

    if not isinstance(reply, str):
        raise TypeError("Reply must be a string")

    limit = expectation.max_characters

    if limit is not None and limit <= 0:
        raise ValueError("Character limit must be positive")

    for pattern in (
        *expectation.required_patterns,
        *expectation.forbidden_patterns,
    ):
        if not pattern:
            raise ValueError("Empty evaluation pattern")
        re.compile(pattern)

    flags = re.IGNORECASE | re.MULTILINE

    missing = tuple(
        pattern
        for pattern in expectation.required_patterns
        if re.search(pattern, reply, flags) is None
    )

    forbidden = tuple(
        pattern
        for pattern in expectation.forbidden_patterns
        if re.search(pattern, reply, flags) is not None
    )

    return ReplyResult(
        nonempty=bool(reply.strip()),
        missing_patterns=missing,
        forbidden_matches=forbidden,
        within_length_limit=(limit is None or len(reply) <= limit),
    )
