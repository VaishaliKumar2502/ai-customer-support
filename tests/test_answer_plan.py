"""Pure contract tests: no model, database, network or Gmail dependencies."""

import pytest

from app.ai.answer_plan import (
    AnswerPlan,
    ComposedReply,
    build_contract,
    composition_violation,
    customer_text,
    plan_violation,
    recover_order,
)
from app.ai.schemas import Issue

POLICY = {
    "brand-and-tone": "Be concise.",
    "escalation-rules": "A colleague handles company actions.",
    "shelving": "A colleague handles shipments. The finished side faces inside.",
    "paddle-boards": "Use combined load. Check the valve and observe for 24 hours.",
}


def info_plan():
    return AnswerPlan(
        action="continue",
        intent="information",
        reason="supported",
        missing_facts=[],
        requirements=[
            {"instruction": "Explain orientation", "policy_id": "shelving:1"}
        ],
    )


def issue_plan(*, order_number=None):
    return AnswerPlan(
        action="continue",
        intent="product_issue",
        reason="supported",
        missing_facts=["Order number"],
        requirements=[
            {
                "instruction": "Explain the applicable follow-up",
                "policy_id": "shelving:1",
            }
        ],
        issue=Issue(
            product="shelving", problem="missing-hardware", order_number=order_number
        ),
        issue_evidence=[{"field": "problem", "evidence_ids": ["C1"]}],
    )


def check(plan, thread="Which side faces inside?", section="shelving", exposed=None):
    return plan_violation(
        plan,
        thread=thread,
        section=section,
        exposed=POLICY if exposed is None else exposed,
    )


def test_supported_information_plan():
    assert check(info_plan()) is None
    contract = build_contract(info_plan(), POLICY)
    assert contract.step == "informational-answer"
    assert len(contract.requirements) == 1


@pytest.mark.parametrize("section", ["brand-and-tone", "escalation-rules", "shelving"])
def test_required_policy_must_be_exposed(section):
    exposed = {k: v for k, v in POLICY.items() if k != section}
    assert check(info_plan(), exposed=exposed) == "required_policy_missing"


@pytest.mark.parametrize("policy_id", ["", "  ", "Made up policy"])
def test_invalid_policy_reference(policy_id):
    plan = info_plan()
    plan.requirements[0].policy_id = policy_id
    assert check(plan) == "unverified_policy_requirement"


def test_unexposed_section_not_valid_evidence():
    plan = info_plan()
    plan.requirements[0].policy_id = "paddle-boards:1"
    assert (
        check(plan, exposed={k: v for k, v in POLICY.items() if k != "paddle-boards"})
        == "unverified_policy_requirement"
    )


def test_brand_policy_alone_cannot_ground_product_answer():
    plan = info_plan()
    plan.requirements[0].policy_id = "brand-and-tone:1"
    assert check(plan) == "missing_domain_evidence"


def test_empty_requirements_rejected():
    plan = info_plan()
    plan.requirements = []
    assert check(plan) == "unverified_policy_requirement"


def test_no_redundant_customer_fact_inventory():
    assert "known_facts" not in AnswerPlan.model_fields
    assert check(info_plan(), "I weigh 75 kg") is None


def test_information_cannot_silently_become_product_fault():
    plan = info_plan()
    plan.issue = Issue(product="shelving", problem="missing-hardware")
    assert check(plan) == "issue_intent_mismatch"


def test_product_issue_requires_structured_issue():
    plan = info_plan()
    plan.intent = "product_issue"
    assert check(plan) == "issue_intent_mismatch"


def test_unsupported_reply_plan_rejected():
    plan = info_plan()
    plan.intent = "unsupported"
    assert check(plan) == "unsupported_reply_plan"


def test_explicit_handoff_not_repaired_into_reply():
    plan = info_plan()
    plan.action = "escalate"
    assert check(plan, exposed={}) is None
    with pytest.raises(ValueError, match="human-only"):
        build_contract(plan, POLICY)


def test_customer_step_has_application_requirements():
    plan = issue_plan()
    assert check(plan, "Missing screws") is None
    contract = build_contract(plan, POLICY)
    assert contract.step == "ask-details"
    assert len(contract.requirements) == 3
    assert any(
        "missing order number" in item["instruction"] for item in contract.requirements
    )


def test_human_only_business_action_cannot_be_composed():
    plan = issue_plan(order_number="123-1234567-1234567")
    assert check(plan, "Missing screws. Order 123-1234567-1234567") is None
    with pytest.raises(ValueError, match="human-only"):
        build_contract(plan, POLICY)


def test_issue_evidence_must_be_customer_text():
    plan = issue_plan()
    plan.issue_evidence[0].evidence_ids = ["C999"]
    assert check(plan, "Missing screws") == "unverified_issue_evidence"


def test_nondefault_issue_fields_require_evidence():
    plan = issue_plan()
    plan.issue.days_since_delivery = 21
    assert check(plan, "Missing screws") == "unverified_issue_evidence"


def test_invented_order_rejected():
    assert (
        check(issue_plan(order_number="123-1234567-1234567"), "Missing screws")
        == "unverified_order_number"
    )


def test_issue_section_mismatch():
    plan = issue_plan()
    plan.issue.product = "paddle-board"
    assert check(plan, "Missing screws") == "issue_section_mismatch"


@pytest.mark.parametrize(
    "text,existing,expected",
    [
        (
            "My order number is missing. Order: 112-4839201-5528341",
            None,
            "112-4839201-5528341",
        ),
        ("Order #112-4839201-5528341", None, "112-4839201-5528341"),
        ("ORDER ID: 112-4839201-5528341", None, "112-4839201-5528341"),
        (
            "Order 112-4839201-5528341. Order 112-4839201-5528341.",
            None,
            "112-4839201-5528341",
        ),
        ("Order 112-4839201-5528341. Order 123-1234567-1234567.", None, None),
        ("My shelf is damaged.", None, None),
        ("Reference 112-4839201-5528341", None, None),
        ("Order: 12345", None, None),
        ("Order: 112-4839201-5528341", "123-1234567-1234567", "123-1234567-1234567"),
    ],
)
def test_order_recovery(text, existing, expected):
    issue = Issue(product="shelving", problem="missing-hardware", order_number=existing)
    recover_order(issue, text)
    assert issue.order_number == expected


def test_support_message_not_customer_evidence():
    thread = "Subject: Test\n\nCustomer (Test <test@example.com>):\nMissing screws.\n\nHarbor & Pine support (support@example.com):\nOrder 123-1234567-1234567 is an example.\n\nCustomer (Test <test@example.com>):\nI have no order number yet."
    plan = issue_plan(order_number="123-1234567-1234567")
    assert "123-1234567-1234567" not in customer_text(thread)
    assert check(plan, thread) == "unverified_order_number"
    plan.issue.order_number = None
    recover_order(plan.issue, customer_text(thread))
    assert plan.issue.order_number is None


def test_customer_history_retained():
    thread = "Subject: Test\n\nCustomer (Test <test@example.com>):\nOrder 112-4839201-5528341.\n\nHarbor & Pine support (support@example.com):\nThanks.\n\nCustomer (Test <test@example.com>):\nMissing screws."
    plan = issue_plan()
    plan.issue_evidence[0].evidence_ids = ["C2"]
    assert check(plan, thread) is None
    recover_order(plan.issue, customer_text(thread))
    assert plan.issue.order_number == "112-4839201-5528341"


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


def test_composition_complete():
    assert composition_violation(draft(), build_contract(info_plan(), POLICY)) is None


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("step", "approved_step_mismatch"),
        ("missing", "requirement_coverage_mismatch"),
        ("duplicate", "requirement_coverage_mismatch"),
        ("unknown", "requirement_coverage_mismatch"),
        ("unassigned", "unassigned_answer_block"),
        ("empty", "empty_answer_block"),
    ],
)
def test_composition_contract_failures(kind, expected):
    result = draft()
    if kind == "step":
        result.approved_step = "ship-part"
    elif kind == "missing":
        result.answer_blocks = []
    elif kind == "duplicate":
        result.answer_blocks *= 2
    elif kind == "unknown":
        result.answer_blocks[0].requirement_ids = [2]
    elif kind == "unassigned":
        result.answer_blocks.append(
            type(result.answer_blocks[0])(requirement_ids=[], text="Extra")
        )
    else:
        result.answer_blocks[0].text = " "
    assert (
        composition_violation(result, build_contract(info_plan(), POLICY)) == expected
    )


def test_handoff_or_commitment_not_repaired():
    result = draft()
    result.answer_blocks = []
    result.action = "escalate"
    assert composition_violation(result, build_contract(info_plan(), POLICY)) is None
    result.action = "reply"
    result.promises_an_action = True
    assert composition_violation(result, build_contract(info_plan(), POLICY)) is None


def test_order_number_substring_is_not_an_identifier():
    assert (
        check(
            issue_plan(order_number="123"), "Missing screws. Order 123-1234567-1234567"
        )
        == "unverified_order_number"
    )


def test_canonical_source_content_is_resolved_not_supplied_by_model():
    plan = info_plan()
    plan.requirements[0].instruction = "Erklären Sie die Ausrichtung"
    assert check(plan) is None
    item = build_contract(plan, POLICY).requirements[0]
    assert item["policy_id"] == "shelving:1"
    assert item["section"] == "shelving"
    assert item["quote"] == POLICY["shelving"]
    assert len(item["source_id"]) == 64


def test_invalid_reference_cannot_build_contract_directly():
    plan = info_plan()
    plan.requirements[0].policy_id = "missing:1"
    with pytest.raises(ValueError, match="Unverified policy requirement"):
        build_contract(plan, POLICY)


def test_render_has_single_source_of_body_and_fixed_signoff():
    result = draft()
    assert (
        result.render()
        == "Hello,\n\nThe finished side faces inside.\n\nHarbor & Pine support"
    )
    assert "reply" not in result.model_dump()
    assert "coverage" not in result.model_dump()


@pytest.mark.parametrize(
    "text,code",
    [
        ("We will ship it.", "unauthorized_commitment"),
        ("I am a bot.", "internal_disclosure"),
        ("Great!", "brand_format"),
        ("word " * 151, "brand_format"),
        ("Harbor & Pine support", "duplicate_sign_off"),
    ],
)
def test_rendered_body_policy_checks(text, code):
    result = draft()
    result.answer_blocks[0].text = text
    assert composition_violation(result, build_contract(info_plan(), POLICY)) == code


@pytest.mark.parametrize("greeting", ["", "  ", "Hello,\nWe will ship it."])
def test_invalid_greeting(greeting):
    result = draft()
    result.greeting = greeting
    assert (
        composition_violation(result, build_contract(info_plan(), POLICY))
        == "invalid_greeting"
    )


def test_grouped_requirements_render_once():
    plan = info_plan()
    plan.requirements.append(plan.requirements[0].model_copy())
    contract = build_contract(plan, POLICY)
    result = draft()
    result.answer_blocks[0].requirement_ids = [1, 2]
    assert composition_violation(result, contract) is None
    assert result.render().count(result.answer_blocks[0].text) == 1
    result.answer_blocks[0].requirement_ids = [1, 2, 2]
    assert composition_violation(result, contract) == "requirement_coverage_mismatch"


def test_handoff_and_commitment_cannot_be_rendered():
    result = draft()
    result.action = "escalate"
    with pytest.raises(ValueError):
        result.render()
    result.action = "reply"
    result.promises_an_action = True
    with pytest.raises(ValueError):
        result.render()


def test_issue_values_require_more_than_reference_membership():
    plan = AnswerPlan(
        action="continue",
        intent="product_issue",
        reason="supported",
        missing_facts=[],
        requirements=[
            {"instruction": "Assess the leak", "policy_id": "paddle-boards:1"}
        ],
        issue=Issue(
            product="paddle-board",
            problem="slow-leak",
            days_since_delivery=12,
            valve_checked=True,
        ),
        issue_evidence=[
            {"field": field, "evidence_ids": ["C1"]}
            for field in ("problem", "days_since_delivery", "valve_checked")
        ],
    )
    text = "I performed the valve check. It arrived 12 days ago."
    assert check(plan, text, section="paddle-boards") is None
    plan.issue.days_since_delivery = 45
    assert check(plan, text, section="paddle-boards") == "unverified_delivery_age"
    plan.issue.days_since_delivery = 12
    assert (
        check(
            plan,
            "I have not checked the valve. It arrived 12 days ago.",
            section="paddle-boards",
        )
        == "unverified_valve_completion"
    )


def test_multiple_orders_do_not_authorize_a_guessed_identifier():
    plan = issue_plan(order_number="123-1234567-1234567")
    assert (
        check(
            plan,
            "Missing screws. Order 123-1234567-1234567. Order 112-1234567-1234567.",
        )
        == "unverified_order_number"
    )


def test_duplicate_field_references_rejected():
    plan = issue_plan()
    plan.issue_evidence.append(plan.issue_evidence[0].model_copy())
    assert check(plan, "Missing screws") == "unverified_issue_evidence"


def test_redundant_final_footer_is_canonicalized_without_repairing_coverage():
    result = draft()
    result.answer_blocks[0].text += "\n\nHarbor & Pine support"
    contract = build_contract(info_plan(), POLICY)
    assert composition_violation(result, contract) is None
    assert result.render().count("Harbor & Pine support") == 1
    result.answer_blocks[0].requirement_ids = [999]
    assert composition_violation(result, contract) == "requirement_coverage_mismatch"


def test_footer_normalization_does_not_hide_unauthorized_commitment():
    result = draft()
    result.answer_blocks[0].text = "We will ship it.\nHarbor & Pine support"
    assert (
        composition_violation(result, build_contract(info_plan(), POLICY))
        == "unauthorized_commitment"
    )
