"""Tests of the support orchestration boundary; models and database are mocked."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from pydantic_ai import ModelRetry

import app.ai.agent as agent
from app.ai.answer_plan import AnswerPlan, ComposedReply, IssueEvidence, build_contract
from app.ai.evidence import capture_evidence
from app.ai.policy_records import catalog
from app.ai.resilience import AIServiceUnavailable, ModelOutputUnavailable
from app.ai.schemas import Issue
from app.ai.validation_failure import IsolatedOutputValidationFailure

POLICY = {
    "brand-and-tone": "Be concise.",
    "escalation-rules": "A colleague handles shipments.",
    "shelving": "The finished side faces inside. Ask for the order number before arranging anything.",
    "shipping": "Published arrival estimates.",
}


def plan():
    return AnswerPlan(
        action="continue",
        intent="information",
        reason="supported",
        missing_facts=[],
        requirements=[
            {"instruction": "Explain orientation", "policy_id": "shelving:1"}
        ],
    )


def draft():
    return ComposedReply(
        action="reply",
        greeting="Hello,",
        approved_step="informational-answer",
        promises_an_action=False,
        answer_blocks=[
            {"requirement_ids": [1], "text": "The finished side faces inside."}
        ],
    )


@pytest.fixture
def policy(monkeypatch):
    context = agent.PolicyContext(POLICY.copy())
    monkeypatch.setattr(agent, "read_policy_snapshot", Mock(return_value=context))
    return context


@pytest.mark.parametrize("reply", ["", "   ", "\n\t"])
def test_empty_reply_is_rejected(reply):
    result = draft()
    result.answer_blocks[0].text = reply
    with pytest.raises(ModelRetry, match="empty_answer_block"):
        agent.check_reply(SimpleNamespace(deps=build_contract(plan(), POLICY)), result)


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
    result = draft()
    result.answer_blocks[0].text = reply
    with pytest.raises(ModelRetry, match="internal_disclosure"):
        agent.check_reply(SimpleNamespace(deps=build_contract(plan(), POLICY)), result)


def test_valid_output_is_accepted():
    result = draft()
    assert (
        agent.check_reply(SimpleNamespace(deps=build_contract(plan(), POLICY)), result)
        is result
    )


def test_writer_handoff_not_retried():
    result = draft()
    result.action = "escalate"
    result.greeting = ""
    result.answer_blocks = []
    assert (
        agent.check_reply(SimpleNamespace(deps=build_contract(plan(), POLICY)), result)
        is result
    )


def test_writer_missing_coverage_requests_repair():
    result = draft()
    result.answer_blocks = []
    with pytest.raises(ModelRetry, match="requirement_coverage_mismatch"):
        agent.check_reply(SimpleNamespace(deps=build_contract(plan(), POLICY)), result)


@pytest.mark.asyncio
async def test_list_sections():
    ctx = SimpleNamespace(
        deps=agent.PlanningContext("Question", "shelving", agent.PolicyContext(POLICY))
    )
    assert await agent.list_sections(ctx) == sorted(POLICY)


@pytest.mark.asyncio
async def test_get_section_uses_exact_snapshot():
    ctx = SimpleNamespace(
        deps=agent.PlanningContext("Question", "shelving", agent.PolicyContext(POLICY))
    )
    with capture_evidence() as records:
        assert await agent.get_section(ctx, "shipping") == catalog(
            {"shipping": POLICY["shipping"]}
        )
        assert await agent.get_section(ctx, "shipping") == catalog(
            {"shipping": POLICY["shipping"]}
        )
    assert records == [{"section": "shipping", "content": POLICY["shipping"]}]


@pytest.mark.asyncio
async def test_missing_section_requests_retry():
    ctx = SimpleNamespace(
        deps=agent.PlanningContext("Question", "shelving", agent.PolicyContext(POLICY))
    )
    with (
        capture_evidence() as records,
        pytest.raises(ModelRetry, match="Section unavailable"),
    ):
        await agent.get_section(ctx, "missing")
    assert records == []


def test_read_policy_snapshot_formats_and_closes_transaction(monkeypatch):
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.execute.return_value.fetchall.return_value = [
        {"section": "shelving", "title": "Assembly", "content": "Face inside."},
        {"section": "shelving", "title": "Hardware", "content": "Request model."},
    ]
    monkeypatch.setattr(agent.db, "connect", Mock(return_value=conn))
    result = agent.read_policy_snapshot()
    assert result.sections == {
        "shelving": "## Assembly\nFace inside.\n\n## Hardware\nRequest model."
    }
    assert conn.execute.call_args_list[0].args == ("SET TRANSACTION READ ONLY",)
    assert "ORDER BY id" in conn.execute.call_args_list[1].args[0]
    conn.transaction.return_value.__exit__.assert_called_once()
    conn.__exit__.assert_called_once()


def test_plan_validator_rejects_false_evidence():
    result = plan()
    result.requirements[0].policy_id = "Invented"
    policy = agent.PolicyContext(POLICY, POLICY.copy())
    ctx = SimpleNamespace(deps=agent.PlanningContext("Question", "shelving", policy))
    with pytest.raises(ModelRetry, match="unverified_policy_requirement"):
        agent.check_plan(ctx, result)


@pytest.mark.asyncio
async def test_information_plan_then_writer(monkeypatch, policy):
    run = AsyncMock(side_effect=[plan(), draft()])
    monkeypatch.setattr(agent, "run_agent", run)
    monkeypatch.setattr(agent.settings, "ai_request_limit", 10)
    with capture_evidence() as records:
        result = await agent.write_reply("Which side faces inside?", "shelving")
    assert result.action == "reply"
    assert result.issue is None
    assert result.reason_code == "approved_plan"
    assert run.await_count == 2
    first, second = run.await_args_list
    assert first.args[0] is agent.support_agent
    assert second.args[0] is agent.writer_agent
    assert first.kwargs["operation"] == "support_plan"
    assert second.kwargs["operation"] == "support_reply"
    assert first.kwargs["request_limit"] + second.kwargs["request_limit"] == 10
    supplied = json.loads(first.args[1])["retrieved_policy"]
    assert {item["section"] for item in supplied} == {
        "brand-and-tone",
        "escalation-rules",
        "shelving",
    }
    approved = json.loads(second.args[1])
    assert approved["approved_step"] == "informational-answer"
    assert approved["requirements"][0]["quote"] == POLICY["shelving"]
    assert {r["section"] for r in records} == {item["section"] for item in supplied}


@pytest.mark.asyncio
async def test_model_handoff_never_calls_writer(monkeypatch, policy):
    result = plan()
    result.action = "escalate"
    result.reason = "uncertain"
    run = AsyncMock(return_value=result)
    monkeypatch.setattr(agent, "run_agent", run)
    outcome = await agent.write_reply("Question", "shelving")
    assert outcome.action == "escalate"
    assert outcome.reason_code == "planner_uncertain"
    assert run.await_count == 1


@pytest.mark.asyncio
async def test_python_business_handoff_precedes_generation(monkeypatch, policy):
    result = plan()
    result.intent = "product_issue"
    result.requirements[0].instruction = "Follow the missing hardware policy"
    result.issue = Issue(product="shelving", problem="missing-hardware")
    result.issue_evidence = [IssueEvidence(field="problem", evidence_ids=["C1"])]
    run = AsyncMock(return_value=result)
    monkeypatch.setattr(agent, "run_agent", run)
    outcome = await agent.write_reply(
        "Missing screws. Order 112-4839201-5528341.", "shelving"
    )
    assert outcome.action == "escalate"
    assert outcome.approved_step == "ship-hardware-kit"
    assert outcome.issue.order_number == "112-4839201-5528341"
    assert run.await_count == 1


@pytest.mark.asyncio
async def test_missing_global_policy_fails_before_model(monkeypatch, policy):
    del policy.sections["escalation-rules"]
    run = AsyncMock()
    monkeypatch.setattr(agent, "run_agent", run)
    with pytest.raises(AIServiceUnavailable, match="Required support policy"):
        await agent.write_reply("Question", "shelving")
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_uncovered_other_routes_human_without_model(monkeypatch, policy):
    run = AsyncMock()
    monkeypatch.setattr(agent, "run_agent", run)
    outcome = await agent.write_reply("Unknown question", "other")
    assert outcome.action == "escalate"
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_plan_cannot_reach_writer(monkeypatch, policy):
    result = plan()
    result.requirements[0].policy_id = "Invented"
    run = AsyncMock(return_value=result)
    monkeypatch.setattr(agent, "run_agent", run)
    with pytest.raises(
        IsolatedOutputValidationFailure, match="unverified_policy_requirement"
    ):
        await agent.write_reply("Question", "shelving")
    assert run.await_count == 1


@pytest.mark.asyncio
async def test_invalid_composition_is_not_approved(monkeypatch, policy):
    result = draft()
    result.answer_blocks = []
    monkeypatch.setattr(agent, "run_agent", AsyncMock(side_effect=[plan(), result]))
    with pytest.raises(
        IsolatedOutputValidationFailure, match="requirement_coverage_mismatch"
    ):
        await agent.write_reply("Question", "shelving")


@pytest.mark.asyncio
async def test_one_request_limit_does_not_allow_unbudgeted_writer(monkeypatch, policy):
    monkeypatch.setattr(agent.settings, "ai_request_limit", 1)
    run = AsyncMock(return_value=plan())
    monkeypatch.setattr(agent, "run_agent", run)
    with pytest.raises(AIServiceUnavailable, match="does not allow composition"):
        await agent.write_reply("Question", "shelving")
    assert run.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "language,word",
    [("English", "rider and gear"), ("German", "einschließlich Ausrüstung")],
)
async def test_controlled_sizing_uses_policy_not_writer(monkeypatch, language, word):
    context = board_context()
    monkeypatch.setattr(agent, "read_policy_snapshot", Mock(return_value=context))
    result = plan()
    result.requirements[0].policy_id = "paddle-boards:1"
    run = AsyncMock(return_value=result)
    monkeypatch.setattr(agent, "run_agent", run)
    outcome = await agent.write_reply("Which size?", "paddle-boards", language=language)
    assert outcome.action == "reply"
    assert word in outcome.reply
    assert outcome.reason_code == "approved_policy_answer"
    assert run.await_count == 1


@pytest.mark.asyncio
async def test_controlled_valve_requires_no_writer(monkeypatch):
    context = board_context()
    monkeypatch.setattr(agent, "read_policy_snapshot", Mock(return_value=context))
    result = plan()
    result.intent = "product_issue"
    result.requirements[0].policy_id = "paddle-boards:5"
    result.issue = Issue(product="paddle-board", problem="slow-leak")
    result.issue_evidence = [IssueEvidence(field="problem", evidence_ids=["C1"])]
    run = AsyncMock(return_value=result)
    monkeypatch.setattr(agent, "run_agent", run)
    outcome = await agent.write_reply("Losing air", "paddle-boards", language="English")
    assert outcome.action == "reply"
    assert outcome.approved_step == "valve-check"
    assert "more than 2 PSI in 24 hours" in outcome.reply
    assert run.await_count == 1


@pytest.mark.asyncio
async def test_uncontrolled_capacity_claim_fails_closed(monkeypatch):
    context = board_context()
    monkeypatch.setattr(agent, "read_policy_snapshot", Mock(return_value=context))
    result = plan()
    result.requirements[0].policy_id = "paddle-boards:2"
    reply = draft()
    reply.answer_blocks[0].text = "The board holds 110 kg."
    monkeypatch.setattr(agent, "run_agent", AsyncMock(side_effect=[result, reply]))
    outcome = await agent.write_reply("Question", "paddle-boards", language="English")
    assert outcome.action == "escalate"
    assert outcome.reason_code == "capacity_requires_controlled_policy"


def board_context():
    from app.ai.policy_answers import APPROVED_SECTION_SHA256

    sections = {}
    for name in APPROVED_SECTION_SHA256:
        path = Path(__file__).resolve().parents[1] / "knowledge_base" / f"{name}.md"
        entries = []
        for block in path.read_text(encoding="utf-8").split("\n## ")[1:]:
            title, _, content = block.partition("\n")
            entries.append(f"## {title.strip()}\n{content.strip()}")
        sections[name] = "\n\n".join(entries)
    return agent.PolicyContext(sections)


def test_plan_validation_diagnostics_do_not_log_model_controlled_text(caplog):
    result = plan()
    result.requirements[0].policy_id = "private customer text not a reference"
    ctx = SimpleNamespace(
        deps=agent.PlanningContext(
            "Question", "shelving", agent.PolicyContext(POLICY, POLICY.copy())
        )
    )
    with caplog.at_level("INFO"), pytest.raises(ModelRetry):
        agent.check_plan(ctx, result)
    assert "invalid_requirement_indices=[1]" in caplog.text
    assert "private customer text not a reference" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,code",
    [
        ("commitment", "model_commitment"),
        ("unsafe_text", "unauthorized_commitment"),
        ("handoff", "writer_escalation"),
    ],
)
async def test_writer_bypass_preserves_safety(monkeypatch, policy, kind, code):
    result = draft()
    if kind == "commitment":
        result.promises_an_action = True
    elif kind == "unsafe_text":
        result.answer_blocks[0].text = "We will ship it."
    else:
        result.action = "escalate"
    monkeypatch.setattr(agent, "run_agent", AsyncMock(side_effect=[plan(), result]))
    outcome = await agent.write_reply("Question", "shelving")
    assert outcome.action == "escalate"
    assert outcome.reason_code == code
    assert outcome.reply == ""


def test_writer_commitment_text_not_repaired():
    result = draft()
    result.answer_blocks[0].text = "We will ship it."
    assert (
        agent.check_reply(SimpleNamespace(deps=build_contract(plan(), POLICY)), result)
        is result
    )


def test_second_local_plan_rejection_is_typed():
    result = plan()
    result.requirements[0].policy_id = "Invented"
    ctx = SimpleNamespace(
        deps=agent.PlanningContext(
            "Question", "shelving", agent.PolicyContext(POLICY, POLICY.copy())
        )
    )
    with pytest.raises(ModelRetry):
        agent.check_plan(ctx, result)
    with pytest.raises(ModelRetry):
        agent.check_plan(ctx, result)
    assert ctx.deps.validation.exhausted_code() == "unverified_policy_requirement"


def test_second_local_composer_rejection_is_typed():
    result = draft()
    result.answer_blocks = []
    ctx = SimpleNamespace(deps=build_contract(plan(), POLICY))
    with pytest.raises(ModelRetry):
        agent.check_reply(ctx, result)
    with pytest.raises(ModelRetry):
        agent.check_reply(ctx, result)
    assert ctx.deps.validation.exhausted_code() == "requirement_coverage_mismatch"


def test_internal_disclosure_is_not_diagnostic_continuation():
    result = draft()
    result.answer_blocks[0].text = "I am an AI assistant."
    ctx = SimpleNamespace(deps=build_contract(plan(), POLICY))
    with pytest.raises(ModelRetry):
        agent.check_reply(ctx, result)
    result.answer_blocks = []
    with pytest.raises(ModelRetry):
        agent.check_reply(ctx, result)


@pytest.mark.asyncio
async def test_only_observed_exhaustion_is_typed_at_agent_boundary(monkeypatch, policy):
    async def invalid_output(*args, **kwargs):
        deps = kwargs["deps"]
        result = plan()
        result.requirements[0].policy_id = "Invented"
        for _ in range(2):
            with pytest.raises(ModelRetry):
                agent.check_plan(SimpleNamespace(deps=deps), result)
        raise ModelOutputUnavailable("SDK exhausted output retries")

    monkeypatch.setattr(agent, "run_agent", invalid_output)
    with pytest.raises(
        IsolatedOutputValidationFailure, match="unverified_policy_requirement"
    ):
        await agent.write_reply("Question", "shelving")


@pytest.mark.asyncio
async def test_unclassified_sdk_failure_remains_terminal(monkeypatch, policy):
    monkeypatch.setattr(
        agent,
        "run_agent",
        AsyncMock(side_effect=ModelOutputUnavailable("Unknown SDK failure")),
    )
    with pytest.raises(ModelOutputUnavailable):
        await agent.write_reply("Question", "shelving")


@pytest.mark.asyncio
@pytest.mark.parametrize("age,expected", [(30, "new-board"), (31, "patch-kit")])
async def test_explicit_post_valve_case_cannot_be_downgraded_by_planner(
    monkeypatch, age, expected
):
    monkeypatch.setattr(
        agent, "read_policy_snapshot", Mock(return_value=board_context())
    )
    run = AsyncMock(side_effect=AssertionError("Planner must not be needed"))
    monkeypatch.setattr(agent, "run_agent", run)
    text = f"I performed the valve check. It still loses 4 PSI in 24 hours. Delivery was {age} days ago. My board is 11 feet, order 123-1234567-1234567."
    with capture_evidence() as evidence:
        out = await agent.write_reply(text, "paddle-boards", language="English")
    assert out.action == "escalate" and out.approved_step == expected
    assert {r["section"] for r in evidence} == {
        "paddle-boards",
        "brand-and-tone",
        "escalation-rules",
    }
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_normal_cooling_needs_no_composer(monkeypatch):
    monkeypatch.setattr(
        agent, "read_policy_snapshot", Mock(return_value=board_context())
    )
    run = AsyncMock(side_effect=AssertionError("No model composition"))
    monkeypatch.setattr(agent, "run_agent", run)
    out = await agent.write_reply(
        "After a cold night the pressure fell from 15 PSI to 13.5 PSI. Is that normal?",
        "paddle-boards",
        language="English",
    )
    assert out.action == "reply" and "1.5 PSI" in out.reply
    run.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,expected,proposal",
    [
        ("slow-leak-first-contact", "reply", None),
        ("slow-leak-after-valve-check", "escalate", "new-board"),
        ("gen-valve-followup-31", "escalate", "patch-kit"),
        ("gen-valve-missing-age", "reply", None),
        ("gen-normal-pressure-loss", "reply", None),
    ],
)
async def test_pressure_cases_through_actual_decision_boundary(
    monkeypatch, name, expected, proposal
):
    import app.ai.decide as decision_module
    from app.ai.schemas import Classification
    from evals.dataset_io import load_dataset

    cases = [
        *load_dataset().cases,
        *load_dataset(Path("evals/datasets/generalization-v1.json")).cases,
    ]
    case = next(c for c in cases if c["name"] == name)
    monkeypatch.setattr(
        agent, "read_policy_snapshot", Mock(return_value=board_context())
    )
    monkeypatch.setattr(
        decision_module,
        "classify",
        AsyncMock(
            return_value=Classification(
                section="paddle-boards",
                language="English",
                needs_human=False,
                reason="Supported",
                acknowledgement="unused",
            )
        ),
    )
    run = AsyncMock(side_effect=AssertionError("Unexpected model call"))
    monkeypatch.setattr(agent, "run_agent", run)
    result = await decision_module.decide(case["email"])
    assert result.action == expected and result.proposed_action == proposal
    if name == "gen-valve-missing-age":
        assert "how many days ago" in result.reply
        assert "order number" not in result.reply and "board size" not in result.reply
    if name == "gen-normal-pressure-loss":
        assert "1.5 PSI" in result.reply and "1 to 2 PSI" in result.reply
    run.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,expected,proposal",
    [
        ("gen-three-panels", "escalate", "full-replacement"),
        ("gen-history-support-number", "reply", None),
        ("panel-cracked-with-details", "escalate", "ship-panels"),
        ("pump-missing-with-order", "escalate", "ship-part"),
        ("missing-hardware-with-order", "escalate", "ship-hardware-kit"),
    ],
)
async def test_verified_issues_through_actual_decision_boundary(
    monkeypatch, name, expected, proposal
):
    import app.ai.decide as decision_module
    from app.ai.schemas import Classification
    from evals.dataset_io import load_dataset

    cases = [
        *load_dataset().cases,
        *load_dataset(Path("evals/datasets/generalization-v1.json")).cases,
    ]
    case = next(c for c in cases if c["name"] == name)
    context = board_context()
    path = Path(__file__).resolve().parents[1] / "knowledge_base" / "shelving.md"
    context.sections["shelving"] = "\n\n".join(
        f"## {block.partition(chr(10))[0].strip()}\n{block.partition(chr(10))[2].strip()}"
        for block in path.read_text(encoding="utf-8").split("\n## ")[1:]
    )
    monkeypatch.setattr(agent, "read_policy_snapshot", Mock(return_value=context))
    monkeypatch.setattr(
        decision_module,
        "classify",
        AsyncMock(
            return_value=Classification(
                section=case["section"],
                language="English",
                needs_human=False,
                reason="Supported",
                acknowledgement="unused",
            )
        ),
    )
    run = AsyncMock(side_effect=AssertionError("Unexpected model call"))
    monkeypatch.setattr(agent, "run_agent", run)
    result = await decision_module.decide(
        case["email"], case.get("has_attachments", False)
    )
    assert result.action == expected and result.proposed_action == proposal
    if name == "gen-history-support-number":
        assert "order number" in result.reply and "board size" in result.reply
        assert "123-1234567-1234567" not in result.reply
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_part_aliases_normalized_even_when_adapter_bypasses_validator(
    monkeypatch, policy
):
    # Different wording from the controlled parser: the original planner still
    # runs and every original evidence/contract check must still pass.
    text = "My HP-S5 has damaged panels 4, 5 and 6. Order 123-1234567-1234567."
    result = plan()
    result.intent = "product_issue"
    result.issue = Issue(
        product="shelving", problem="damaged-panels", part_numbers=["4", "5", "6"]
    )
    result.issue_evidence = [
        IssueEvidence(field="problem", evidence_ids=["C1"]),
        IssueEvidence(field="part_numbers", evidence_ids=["C1"]),
    ]
    run = AsyncMock(return_value=result)
    monkeypatch.setattr(agent, "run_agent", run)
    out = await agent.write_reply(text, "shelving", language="English")
    assert out.action == "escalate" and out.approved_step == "full-replacement"
    assert out.issue.part_numbers == ["HP-S5-04", "HP-S5-05", "HP-S5-06"]
    assert run.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "attachments,needs_human,code",
    [(True, False, "attachment"), (False, True, "classifier_escalation")],
)
async def test_explicit_issue_cannot_bypass_mandatory_handoff(
    monkeypatch, attachments, needs_human, code
):
    import app.ai.decide as decision_module
    from app.ai.schemas import Classification

    monkeypatch.setattr(
        decision_module,
        "classify",
        AsyncMock(
            return_value=Classification(
                section="shelving",
                language="English",
                needs_human=needs_human,
                reason="Mandatory human review",
                acknowledgement="unused",
            )
        ),
    )
    blocked = AsyncMock(side_effect=AssertionError("Support route must not run"))
    monkeypatch.setattr(decision_module, "write_reply", blocked)
    result = await decision_module.decide(
        "Three panels 4, 5 and 6 on my HP-S5 arrived cracked. Order 123-1234567-1234567.",
        attachments,
    )
    assert result.action == "escalate" and result.reason_code == code
    assert result.proposed_action is None
    blocked.assert_not_awaited()
