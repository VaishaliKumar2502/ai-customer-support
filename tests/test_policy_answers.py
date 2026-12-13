"""Owner-controlled policy content and version checks; no external requests."""

import hashlib
from pathlib import Path

import pytest

from app.ai.policy_answers import (
    APPROVED_SECTION_SHA256,
    CAPACITIES,
    capacity_guidance,
    controlled_answer,
    uncontrolled_weight_claim,
)
from app.ai.policy_records import catalog, policy_records
from app.ai.security import reply_violation


def section_from_file(name: str) -> str:
    """Match the existing seed script and database section representation."""
    path = Path(__file__).resolve().parents[1] / "knowledge_base" / f"{name}.md"
    entries = []
    for block in path.read_text(encoding="utf-8").split("\n## ")[1:]:
        title, _, content = block.partition("\n")
        entries.append(f"## {title.strip()}\n{content.strip()}")
    return "\n\n".join(entries)


@pytest.fixture
def board_policy():
    return {name: section_from_file(name) for name in APPROVED_SECTION_SHA256}


def render(
    exposed,
    *,
    refs=None,
    step="informational-answer",
    language="English",
    thread="Question",
    section="paddle-boards",
):
    return controlled_answer(
        section=section,
        step=step,
        selected_ids={"paddle-boards:1"} if refs is None else refs,
        exposed=exposed,
        thread=thread,
        language=language,
    )


def test_policy_catalog_keeps_complete_heading_blocks_and_continuations(board_policy):
    records = policy_records(board_policy)
    assert records["paddle-boards:1"].title == "Sizes"
    assert records["paddle-boards:4"].title == "Valve check for slow leaks"
    assert "more than 2 PSI in 24 hours" in records["paddle-boards:4"].content
    assert all(len(r.source_id) == 64 for r in records.values())
    assert all("source_id" not in entry for entry in catalog(board_policy))


def test_reference_stable_after_optional_section_exposure(board_policy):
    before = policy_records(board_policy)
    after = policy_records({**board_policy, "other": "## New\nOther policy"})
    assert all(after[key] == value for key, value in before.items())


def test_source_identity_changes_with_policy_content():
    before = policy_records({"test": "## Heading\nOriginal"})["test:1"]
    after = policy_records({"test": "## Heading\nChanged"})["test:1"]
    assert before.policy_id == after.policy_id  # request-local reference only
    assert before.source_id != after.source_id


def test_pinned_policy_matches_repository_knowledge(board_policy):
    assert {
        k: hashlib.sha256(v.encode()).hexdigest() for k, v in board_policy.items()
    } == APPROVED_SECTION_SHA256
    sizing = policy_records(board_policy)["paddle-boards:1"].content
    assert "including any gear" in sizing
    for band in CAPACITIES:
        assert f"{band.model}: riders up to {band.maximum_kg} kg." in sizing
    assert [band.maximum_kg for band in CAPACITIES] == [85, 110, 130]


@pytest.mark.parametrize(
    "language,qualifier",
    [
        ("English", "combined weight of rider and gear"),
        ("German", "Gesamtgewicht einschließlich Ausrüstung"),
        ("de-DE", "Gesamtgewicht einschließlich Ausrüstung"),
        ("en-US", "combined weight of rider and gear"),
    ],
)
def test_sizing_guide_includes_all_limits_and_combined_load(
    board_policy, language, qualifier
):
    outcome = render(board_policy, language=language)
    assert outcome is not None and outcome.reply is not None
    assert qualifier in outcome.reply
    assert all(f"{band.maximum_kg} kg" in outcome.reply for band in CAPACITIES)
    assert reply_violation(outcome.reply) is None


@pytest.mark.parametrize(
    "body",
    [
        "I weigh 73 kg, not including equipment.",
        "My total is 85 kg including gear.",
        "We have 131 kg of combined load.",
        "Which board is best?",
    ],
)
def test_sizing_does_not_invent_customer_quantities(board_policy, body):
    outcome = render(board_policy, thread=body)
    assert outcome.reply is not None
    assert capacity_guidance("en") in outcome.reply
    assert "Above 130 kg, none" in outcome.reply
    assert "Over 85 through 110 kg" in outcome.reply
    assert "Over 110 through 130 kg" in outcome.reply


@pytest.mark.parametrize(
    "language,followup",
    [
        ("English", "more than 2 PSI in 24 hours"),
        ("German", "mehr als 2 PSI in 24 Stunden"),
    ],
)
def test_valve_approved_step_includes_full_procedure_even_when_planner_omits_valve_record(
    board_policy, language, followup
):
    outcome = render(
        board_policy, refs={"paddle-boards:5"}, step="valve-check", language=language
    )
    assert outcome.reply is not None
    assert "15 PSI" in outcome.reply
    assert followup in outcome.reply
    assert all(f"{n}. " in outcome.reply for n in range(1, 5))
    assert reply_violation(outcome.reply) is None


@pytest.mark.parametrize("section", list(APPROVED_SECTION_SHA256))
def test_modified_policy_fails_closed(board_policy, section):
    board_policy[section] += "\nRevised policy."
    outcome = render(board_policy)
    assert outcome.reply is None
    assert outcome.reason_code == "policy_revision_unapproved"


def test_renamed_heading_cannot_bypass_revision_guard(board_policy):
    board_policy["paddle-boards"] = board_policy["paddle-boards"].replace(
        "## Sizes", "## New heading"
    )
    assert render(board_policy).reason_code == "policy_revision_unapproved"


def test_missing_global_policy_fails_closed(board_policy):
    del board_policy["brand-and-tone"]
    assert render(board_policy).reason_code == "policy_revision_unapproved"


def test_unselected_or_unknown_record_not_accepted(board_policy):
    assert (
        render(board_policy, refs={"shipping:1"}).reason_code
        == "policy_reference_invalid"
    )


def test_mixed_selected_policies_do_not_drop_questions(board_policy):
    board_policy["shipping"] = "## Delivery\nShipping estimates"
    outcome = render(board_policy, refs={"paddle-boards:1", "shipping:1"})
    assert outcome.reply is None
    assert outcome.reason_code == "mixed_policy_requires_review"


def test_global_policy_reference_does_not_trigger_mixed_domain(board_policy):
    assert render(board_policy, refs={"paddle-boards:1", "brand-and-tone:1"}).reply


def test_unsupported_language_is_not_silently_defaulted_to_english(board_policy):
    outcome = render(board_policy, language="French")
    assert outcome.reply is None
    assert outcome.reason_code == "policy_language_unsupported"


def test_ordinary_information_retains_composer(board_policy):
    assert render(board_policy, refs={"paddle-boards:2"}) is None


def test_unrelated_valve_intent_is_not_silently_rendered(board_policy):
    outcome = render(board_policy, refs={"paddle-boards:1"}, step="valve-check")
    assert outcome.reason_code == "mixed_policy_requires_review"


@pytest.mark.parametrize(
    "reply", ["It supports 110 kg.", "Bis 85kg.", "134 kilograms", "220 lbs", "80,5 kg"]
)
def test_freeform_weight_claim_in_board_context_requires_review(board_policy, reply):
    assert uncontrolled_weight_claim(reply, board_policy)


def test_weight_guard_not_a_generic_block_on_numbers(board_policy):
    assert not uncontrolled_weight_claim("Inflate to 15 PSI.", board_policy)
    assert not uncontrolled_weight_claim("110 kg", {"shelving": "Different policy"})


@pytest.mark.parametrize(
    "text,expected",
    [
        (
            "The combined weight is 85 kg.",
            "10'6\" All-round is the smallest listed board within its 85 kg capacity.",
        ),
        (
            "The combined weight is 85.01 kg.",
            "11' All-round is the smallest listed board within its 110 kg capacity.",
        ),
        (
            "The combined weight is 130.01 kg.",
            "none of the listed boards is within its rated limit",
        ),
    ],
)
def test_controlled_personalization_boundaries(board_policy, text, expected):
    outcome = render(board_policy, thread=text)
    assert outcome.reply is not None
    assert expected in outcome.reply
    assert reply_violation(outcome.reply) is None


@pytest.mark.parametrize(
    "language,phrase", [("English", "1 to 2 PSI"), ("German", "1 bis 2 PSI")]
)
def test_inflation_policy_needs_no_freeform_composition(board_policy, language, phrase):
    outcome = render(board_policy, refs={"paddle-boards:3"}, language=language)
    assert outcome.reply is not None and phrase in outcome.reply
    assert reply_violation(outcome.reply) is None
