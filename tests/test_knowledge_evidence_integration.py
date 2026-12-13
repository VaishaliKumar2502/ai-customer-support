"""Check the actual per-request evidence boundary with no live database/model."""

from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry

from app.ai import agent
from app.ai.evidence import capture_evidence


@pytest.mark.asyncio
async def test_tool_records_exact_return_value():
    context = agent.PlanningContext(
        "Question", "shelving", agent.PolicyContext({"shelving": "## Test\nText"})
    )
    with capture_evidence() as records:
        result = await agent.get_section(SimpleNamespace(deps=context), "shelving")
    assert records == [{"section": "shelving", "content": "## Test\nText"}]
    assert result == [
        {
            "policy_id": "shelving:1",
            "section": "shelving",
            "title": "Test",
            "content": "## Test\nText",
        }
    ]


@pytest.mark.asyncio
async def test_failed_tool_does_not_record_evidence():
    context = agent.PlanningContext("Question", "shelving", agent.PolicyContext({}))
    with capture_evidence() as records, pytest.raises(ModelRetry):
        await agent.get_section(SimpleNamespace(deps=context), "missing")
    assert records == []


def test_prefetched_policy_is_captured_and_request_local():
    first = agent.PolicyContext({"shelving": "Policy one"})
    second = agent.PolicyContext({"shelving": "Policy two"})
    with capture_evidence() as one:
        first.expose("shelving")
    with capture_evidence() as two:
        second.expose("shelving")
    assert one == [{"section": "shelving", "content": "Policy one"}]
    assert two == [{"section": "shelving", "content": "Policy two"}]
