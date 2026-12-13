"""Source-backed issue handling: no live provider, database or Gmail calls."""

from pathlib import Path

import pytest

from app.ai.answer_plan import AnswerPlan, normalize_plan, plan_violation
from app.ai.customer_evidence import canonical_panel_parts, normalize_panel_aliases
from app.ai.rules import resolve_issue
from app.ai.schemas import Issue
from app.ai.verified_issues import verified_claim, verified_issue_outcome
from evals.dataset_io import load_dataset


@pytest.fixture
def policy():
    root = Path(__file__).resolve().parents[1] / "knowledge_base"
    sections = {}
    for name in ("brand-and-tone", "escalation-rules", "paddle-boards", "shelving"):
        entries = []
        for block in (
            (root / f"{name}.md").read_text(encoding="utf-8").split("\n## ")[1:]
        ):
            title, _, body = block.partition("\n")
            entries.append(f"## {title.strip()}\n{body.strip()}")
        sections[name] = "\n\n".join(entries)
    return sections


ORDER = "Order 123-1234567-1234567."


@pytest.mark.parametrize(
    "claim,parts,step",
    [
        ("Panel 4 of my HP-S3 bookcase is cracked.", ["HP-S3-04"], "ship-panels"),
        (
            "Two panels 4 and 5 on my HP-S5 arrived damaged.",
            ["HP-S5-04", "HP-S5-05"],
            "ship-panels",
        ),
        (
            "Three panels 4, 5 and 6 on my HP-S5 arrived cracked.",
            ["HP-S5-04", "HP-S5-05", "HP-S5-06"],
            "full-replacement",
        ),
        (
            "Three panels 4, 5, and 6 on my HP-S5 arrived cracked.",
            ["HP-S5-04", "HP-S5-05", "HP-S5-06"],
            "full-replacement",
        ),
        (
            "Four panels 1, 2, 3 and 4 on my HP-C9 arrived broken.",
            ["HP-C9-01", "HP-C9-02", "HP-C9-03", "HP-C9-04"],
            "full-replacement",
        ),
    ],
)
def test_part_counts_and_canonical_ids(policy, claim, parts, step):
    out = verified_issue_outcome(f"{claim} {ORDER}", "shelving", policy, "English")
    assert out.action == "escalate" and out.approved_step == step
    assert out.issue.part_numbers == parts and resolve_issue(out.issue) == step
    assert not out.promises_an_action


@pytest.mark.parametrize(
    "claim",
    [
        "Three panels 4 and 5 on my HP-S5 arrived cracked.",
        "Three panels 4, 4 and 5 on my HP-S5 arrived cracked.",
        "Panel 7 of my HP-S3 bookcase is cracked.",
        "Panel 0 of my HP-C4 is cracked.",
    ],
)
def test_conflicting_or_invalid_parts_never_get_a_proposal(policy, claim):
    out = verified_issue_outcome(f"{claim} {ORDER}", "shelving", policy, "English")
    assert out.action == "escalate" and out.approved_step is None and out.issue is None


@pytest.mark.parametrize(
    "text",
    [
        "If three panels 4, 5 and 6 on my HP-S5 arrive cracked, what should I do?",
        "Panel 4 of my HP-S3 bookcase is not cracked.",
        "Panel 4 of my HP-S3 bookcase is cracked?",
        "Panel 4 of my HP-S3 bookcase is cracked. Can I get a refund?",
        "The pump was missing from my paddle board. I also need a different fin.",
        "The pump was missing from my paddle board. It was later found.",
        "Panel 4 of my HP-S3 is cracked. Panel 5 of my HP-S5 is cracked.",
        "The pump was missing from my paddle board. The seam also split.",
    ],
)
def test_uncertain_and_mixed_inputs_not_automatically_resolved(text):
    assert verified_claim(text) is None


def test_missing_order_only_requests_missing_information(policy):
    out = verified_issue_outcome(
        "Panel 4 of my HP-S3 bookcase is cracked.", "shelving", policy, "English"
    )
    assert out.action == "reply" and out.approved_step == "ask-details"
    assert "order number" in out.reply and "photo" not in out.reply
    assert "board size" not in out.reply


def test_conflicting_order_numbers_never_authorize_proposal(policy):
    text = (
        f"Panel 4 of my HP-S3 bookcase is cracked. {ORDER} Order 124-1234567-1234567."
    )
    out = verified_issue_outcome(text, "shelving", policy, "English")
    assert out.action == "escalate" and out.approved_step is None


def test_changed_policy_never_runs_stale_rule(policy):
    policy["shelving"] += "\nChanged rule."
    out = verified_issue_outcome(
        f"Panel 4 of my HP-S3 bookcase is cracked. {ORDER}",
        "shelving",
        policy,
        "English",
    )
    assert out.action == "escalate" and out.approved_step is None
    assert out.reason_code == "policy_revision_unapproved"


def test_wrong_section_cannot_approve_issue(policy):
    out = verified_issue_outcome(
        f"Panel 4 of my HP-S3 bookcase is cracked. {ORDER}",
        "shipping",
        policy,
        "English",
    )
    assert out.action == "escalate" and out.approved_step is None


@pytest.mark.parametrize(
    "part", ["pump", "fin", "paddle", "leash", "valve wrench", "carry bag"]
)
def test_accessory_family_not_one_case(policy, part):
    out = verified_issue_outcome(
        f"The {part} was missing from my paddle board.",
        "paddle-boards",
        policy,
        "English",
    )
    assert out.action == "reply" and out.issue.problem == "missing-accessory"
    assert "order number" in out.reply and "board size" in out.reply
    assert out.approved_step == "ask-details"


def test_accessory_complete_details_require_human(policy):
    out = verified_issue_outcome(
        f"My 11' board arrived without the pump. {ORDER}",
        "paddle-boards",
        policy,
        "English",
    )
    assert out.action == "escalate" and out.approved_step == "ship-part"


def test_accessory_missing_size_no_proposal(policy):
    out = verified_issue_outcome(
        f"The pump was missing from my paddle board. {ORDER}",
        "paddle-boards",
        policy,
        "English",
    )
    assert out.action == "escalate" and out.approved_step is None


def test_hardware_complete_details_require_human(policy):
    out = verified_issue_outcome(
        f"My HP-S3 arrived without screws. {ORDER}", "shelving", policy, "English"
    )
    assert out.action == "escalate" and out.approved_step == "ship-hardware-kit"


def test_support_example_is_never_customer_order(policy):
    case = next(
        c
        for c in load_dataset(Path("evals/datasets/generalization-v1.json")).cases
        if c["name"] == "gen-history-support-number"
    )
    out = verified_issue_outcome(case["email"], "paddle-boards", policy, "English")
    assert out.action == "reply" and out.issue.order_number is None
    assert "order number" in out.reply and "board size" in out.reply
    assert "123-1234567-1234567" not in out.reply
    assert out.approved_step == "ask-details"


def test_historical_issue_without_explicit_missing_order_not_reopened():
    text = "Customer (Test <test@example.com>):\nThe pump was missing from my paddle board.\n\nHarbor & Pine support (support@example.com):\nYour case was closed.\n\nCustomer (Test <test@example.com>):\nWhat happens next?"
    assert verified_claim(text) is None


@pytest.mark.parametrize(
    "aliases,expected",
    [
        (["4", "5", "6"], ["HP-S5-04", "HP-S5-05", "HP-S5-06"]),
        (["HP-S5-4", "05", "HP-S5-06"], ["HP-S5-04", "HP-S5-05", "HP-S5-06"]),
        (["4", "5"], None),
        (["4", "5", "7"], None),
        (["HP-S3-04", "5", "6"], None),
        (["4", "4", "6"], None),
    ],
)
def test_only_exact_complete_aliases_normalized(aliases, expected):
    text = "Three panels 4, 5 and 6 on my HP-S5 arrived cracked."
    assert normalize_panel_aliases(aliases, text, text) == expected


def test_range_is_not_partial_part_list():
    assert canonical_panel_parts("Panels 4-6 on my HP-S5 arrived cracked.") is None


def test_normalization_never_uses_unreferenced_or_support_text():
    thread = "Customer (Test <test@example.com>):\nMy HP-S5 has damaged panels.\n\nHarbor & Pine support (support@example.com):\nPanels 4, 5 and 6 on HP-S5.\n\nCustomer (Test <test@example.com>):\nWhat should I do?"
    plan = AnswerPlan(
        action="continue",
        intent="product_issue",
        reason="supported",
        missing_facts=[],
        requirements=[
            {"instruction": "Follow damage policy", "policy_id": "shelving:4"}
        ],
        issue=Issue(
            product="shelving", problem="damaged-panels", part_numbers=["4", "5", "6"]
        ),
        issue_evidence=[
            {"field": "problem", "evidence_ids": ["C1"]},
            {"field": "part_numbers", "evidence_ids": ["C1"]},
        ],
    )
    assert normalize_plan(plan, thread) is plan


def test_normalized_plan_still_passes_original_validator(policy):
    thread = "Three panels 4, 5 and 6 on my HP-S5 arrived cracked."
    plan = AnswerPlan(
        action="continue",
        intent="product_issue",
        reason="supported",
        missing_facts=[],
        requirements=[
            {"instruction": "Follow damage policy", "policy_id": "shelving:4"}
        ],
        issue=Issue(
            product="shelving", problem="damaged-panels", part_numbers=["4", "5", "6"]
        ),
        issue_evidence=[
            {"field": "problem", "evidence_ids": ["C1"]},
            {"field": "part_numbers", "evidence_ids": ["C1"]},
        ],
    )
    normalized = normalize_plan(plan, thread)
    assert normalized.issue.part_numbers == ["HP-S5-04", "HP-S5-05", "HP-S5-06"]
    assert (
        plan_violation(normalized, thread=thread, section="shelving", exposed=policy)
        is None
    )
    assert plan.issue.part_numbers == ["4", "5", "6"]


def test_unpadded_source_identifier_is_canonical():
    assert canonical_panel_parts("HP-S5-4 is cracked.") == {"HP-S5-04"}


def test_normalization_does_not_repair_wrong_evidence_reference(policy):
    thread = "Three panels 4, 5 and 6 on my HP-S5 arrived cracked."
    plan = AnswerPlan(
        action="continue",
        intent="product_issue",
        reason="supported",
        missing_facts=[],
        requirements=[
            {"instruction": "Follow damage policy", "policy_id": "shelving:4"}
        ],
        issue=Issue(
            product="shelving", problem="damaged-panels", part_numbers=["4", "5", "6"]
        ),
        issue_evidence=[
            {"field": "problem", "evidence_ids": ["C1"]},
            {"field": "part_numbers", "evidence_ids": ["C999"]},
        ],
    )
    normalized = normalize_plan(plan, thread)
    assert normalized is plan
    assert (
        plan_violation(normalized, thread=thread, section="shelving", exposed=policy)
        == "unverified_issue_evidence"
    )
