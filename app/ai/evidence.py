"""Opt-in, task-local capture of successful knowledge tool results."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_capture: ContextVar[list[dict[str, str]] | None] = ContextVar(
    "knowledge_capture", default=None
)


@contextmanager
def capture_evidence() -> Iterator[list[dict[str, str]]]:
    records: list[dict[str, str]] = []
    token = _capture.set(records)
    try:
        yield records
    finally:
        _capture.reset(token)


def record_section(section: str, content: str) -> None:
    records = _capture.get()
    if records is not None:
        records.append({"section": section, "content": content})
