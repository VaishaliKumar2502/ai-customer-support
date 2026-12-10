"""Check the actual tool boundary without contacting the database or model."""

import pytest
from pydantic_ai import ModelRetry

from app.ai import agent
from app.ai.evidence import capture_evidence


def test_tool_records_exact_return_value(monkeypatch):
    monkeypatch.setattr(
        agent.db, "get_section", lambda section: [{"title": "Test", "content": "Text"}]
    )
    with capture_evidence() as records:
        result = agent.get_section("shelving")
    assert records == [{"section": "shelving", "content": result}]
    assert result == "## Test\nText"


def test_failed_tool_does_not_record_evidence(monkeypatch):
    monkeypatch.setattr(agent.db, "get_section", lambda section: [])
    with capture_evidence() as records, pytest.raises(ModelRetry):
        agent.get_section("missing")
    assert records == []
