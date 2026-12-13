"""Exercise the locked SDK's real output-retry boundary without provider I/O."""

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from app.ai.agent import PlanningContext, PolicyContext, check_plan
from app.ai.answer_plan import AnswerPlan
from app.ai.resilience import ModelOutputUnavailable, run_agent


@pytest.mark.asyncio
async def test_sdk_exhaustion_preserves_application_validation_observation():
    calls = []

    def invalid_plan(messages, info):
        calls.append(1)
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=info.output_tools[0].name,
                    args={
                        "action": "continue",
                        "intent": "information",
                        "reason": "supported",
                        "missing_facts": [],
                        "requirements": [
                            {"instruction": "Answer", "policy_id": "unknown"}
                        ],
                        "issue": None,
                        "issue_evidence": [],
                    },
                    tool_call_id=f"invalid-{len(calls)}",
                )
            ]
        )

    fake_agent = Agent(
        FunctionModel(invalid_plan),
        output_type=AnswerPlan,
        deps_type=PlanningContext,
        retries=1,
    )
    fake_agent.output_validator(check_plan)
    policies = {
        "brand-and-tone": "Tone",
        "escalation-rules": "Rules",
        "shelving": "Assembly",
    }
    context = PlanningContext(
        "Question", "shelving", PolicyContext(policies, policies.copy())
    )
    with pytest.raises(ModelOutputUnavailable):
        await run_agent(fake_agent, "Synthetic question", "support_plan", deps=context)
    assert len(calls) == 2
    assert context.validation.exhausted_code() == "unverified_policy_requirement"
