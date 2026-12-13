"""Version-bound pressure workflows using explicit customer claims.

These narrow rules supplement, not replace, classification and human review.
A reported measurement is not an authenticated fact or physical diagnosis.
"""

import re
from dataclasses import dataclass
from decimal import Decimal

from app.ai.customer_evidence import (
    confirmed_pressure_threshold,
    customer_records,
    customer_text,
    delivery_ages,
    explicit_orders,
    explicit_valve_completion,
)
from app.ai.policy_answers import (
    BOARD_SECTION,
    approved_board_policy,
    language_code,
    valve_guidance,
)
from app.ai.rules import resolve_issue
from app.ai.schemas import Issue
from app.ai.security import SIGN_OFF, latest_customer, reply_violation


@dataclass(frozen=True)
class PressureOutcome:
    reply: str | None = None
    issue: Issue | None = None
    step: str | None = None
    reason_code: str = "approved_policy_answer"


# Recognize only the three listed sizes, with explicit units. A number alone is
# not a size, and multiple different sizes require clarification.
_BOARD_SIZE = re.compile(
    r"(?<![\w\d.,])(?:(10|12)\s*(?:['’′]\s*6(?!\d|\.\d)\s*(?:[\"”″])?|"
    r"(?:feet|foot|ft)\s*6\s*(?:inches|inch|in)\b)|"
    r"(11)\s*(?:['’′]|feet\b|foot\b|ft\b)(?!\s*(?:\d|\.\d)))",
    re.I,
)
_SIZE_UNCERTAIN = re.compile(
    r"\b(?:not|never|if|maybe|about|approximately|around|or|example|instead)\b", re.I
)


def stated_board_sizes(text: str) -> set[str]:
    sizes = set()
    for clause in re.split(r"(?<!\d)[.!?]|[.!?](?!\d)|\n+", text):
        if not re.search(r"\bboard\b", clause, re.I) or _SIZE_UNCERTAIN.search(clause):
            continue
        for match in _BOARD_SIZE.finditer(clause):
            sizes.add(f"{match.group(1)}'6" if match.group(1) else "11")
    return sizes


def explicit_post_valve_followup(thread: str) -> bool:
    """Require completed check and current continuing loss, not a mere mention."""
    records = customer_records(thread)
    latest = next(reversed(records.values()), "")
    return explicit_valve_completion(
        customer_text(thread)
    ) and confirmed_pressure_threshold(latest)


# A deliberately narrow fast path for a single measured cooling question.
# Free-form/multi-intent/ambiguous requests still use the planner.
_MEASURED_COOLING = re.compile(
    r"(?:after\s+a\s+(?:cool|cold|chilly)\s+night\s+)?"
    r"(?:my\s+board(?:'s)?\s+|the\s+board(?:'s)?\s+|the\s+|my\s+)?"
    r"pressure\s+(?:decreased|dropped|fell|went down)\s+from\s+"
    r"(\d{1,2}(?:\.\d{1,2})?)\s*psi\s+to\s+"
    r"(\d{1,2}(?:\.\d{1,2})?)\s*psi"
    r"(?:\s+(?:overnight|during\s+the\s+night)"
    r"(?:\s+(?:as|when)\s+(?:the\s+)?air\s+cooled(?:\s+down)?)?)?",
    re.I,
)
_NORMAL_QUESTION = re.compile(
    r"is\s+(?:that|this|it)\s+(?:normal|expected|within\s+the\s+normal\s+range)\s*\?",
    re.I,
)


def measured_cooling_loss(thread: str) -> Decimal | None:
    latest = next(reversed(customer_records(thread).values()), "")
    # A complete two-sentence request, not arbitrary substring recognition.
    pieces = re.split(r"(?<!\d)\.\s+|\.(?!\d)\s+|\n+", latest.strip())
    if len(pieces) != 2 or not _NORMAL_QUESTION.fullmatch(pieces[1].strip()):
        return None
    statement = pieces[0].strip().rstrip(".")
    match = _MEASURED_COOLING.fullmatch(statement)
    if not match or not re.search(r"\b(?:cool|cold|chilly|cooled)\b", statement, re.I):
        return None
    before, after = map(Decimal, match.groups())
    loss = before - after
    if 12 <= after < before <= 15 and 1 <= loss <= 2:
        return loss
    return None


# Only uncomplicated first-contact reports. Full matching prevents a recognized
# phrase from swallowing a second request or a completed diagnostic.
_FIRST_CONTACT = re.compile(
    r"(?:my|the) (?:inflatable )?(?:paddle )?board "
    r"(?:is (?:soft|deflated) (?:every morning|each morning|overnight)"
    r"|(?:loses|is losing) air (?:overnight|every night|every morning|slowly)"
    r"|(?:has|seems to have) a slow leak)"
    r"[.!]?(?:\s+(?:i (?:think|suspect) it has a leak[.!]?"
    r"|(?:what should i do|how can i check (?:it|for a leak))\?))?",
    re.I,
)


def explicit_first_contact_leak(thread: str) -> bool:
    records = customer_records(thread)
    if len(records) != 1 or re.search(r"^Harbor & Pine support \(", thread, re.M):
        return False
    text = " ".join(next(iter(records.values())).split())
    return _FIRST_CONTACT.fullmatch(text) is not None


def _reply(
    thread: str,
    language: str,
    body: str,
    *,
    issue: Issue | None = None,
    step: str | None = None,
) -> PressureOutcome:
    name, _ = latest_customer(thread)
    if language == "de":
        greeting = f"Hallo {name}," if name else "Guten Tag,"
    else:
        greeting = f"Hi {name}," if name else "Hello,"
    rendered = f"{greeting}\n\n{body}\n\n{SIGN_OFF}"
    if reply_violation(rendered):
        return PressureOutcome(reason_code="controlled_answer_policy_violation")
    return PressureOutcome(
        reply=rendered, issue=issue, step=step or ("ask-details" if issue else None)
    )


_ADDITIONAL_HANDOFF = re.compile(
    r"\b(?:refund|money back|chargeback|lawyer|injur(?:y|ed)|unsafe|safety|"
    r"split seam|bad review|manager|human|call me|speak to|talk to)\b",
    re.I,
)


def pressure_outcome(
    thread: str, section: str, exposed: dict[str, str], language: str
) -> PressureOutcome | None:
    followup = explicit_post_valve_followup(thread)
    loss = (
        measured_cooling_loss(thread)
        if section == BOARD_SECTION and not followup
        else None
    )
    first_contact = (
        section == BOARD_SECTION
        and not followup
        and loss is None
        and explicit_first_contact_leak(thread)
    )
    if not followup and loss is None and not first_contact:
        return None
    if section != BOARD_SECTION:
        # A classification mistake must not bypass an explicit continued leak.
        return PressureOutcome(reason_code="post_valve_section_mismatch")
    if not approved_board_policy(exposed):
        return PressureOutcome(reason_code="policy_revision_unapproved")
    if followup:
        text = customer_text(thread)
        # Do not turn a recognizable mixed mandatory-handoff request into a
        # routine clarification or attach a product-specific proposal to it.
        if _ADDITIONAL_HANDOFF.search(text):
            return PressureOutcome(reason_code="post_valve_mixed_handoff")
        ages, orders, sizes = (
            delivery_ages(text),
            explicit_orders(text),
            stated_board_sizes(text),
        )
        # Conflicting information requires review; never pick a convenient value.
        if any(len(values) > 1 for values in (ages, orders, sizes)):
            return PressureOutcome(reason_code="post_valve_conflicting_facts")
        age = next(iter(ages), None)
        order = next(iter(orders), None)
        issue = Issue(
            product="paddle-board",
            problem="slow-leak",
            valve_checked=True,
            days_since_delivery=age,
            order_number=order,
        )
        if age is not None and order and sizes:
            return PressureOutcome(
                issue=issue, step=resolve_issue(issue), reason_code="business_rule"
            )
        # The existing Issue contract does not represent board size. If it alone
        # is missing, hand off without a proposal rather than fabricate a field
        # or contradict resolve_issue at the final decision boundary.
        if age is not None and order:
            return PressureOutcome(reason_code="post_valve_board_size_unverified")
        code = language_code(language)
        if code is None:
            return PressureOutcome(reason_code="policy_language_unsupported")
        missing = []
        if code == "de":
            if not order:
                missing.append("Bestellnummer")
            if not sizes:
                missing.append("Boardgröße")
            if age is None:
                missing.append("vor wie vielen Tagen das Board angekommen ist")
            body = (
                "Da der Druckverlust nach der Ventilprüfung anhält, teilen Sie uns bitte noch Folgendes mit: "
                + "; ".join(missing)
                + "."
            )
        else:
            if not order:
                missing.append("order number")
            if not sizes:
                missing.append("board size")
            if age is None:
                missing.append("how many days ago the board arrived")
            body = (
                "As the pressure loss continues after the valve check, please provide the following missing information: "
                + "; ".join(missing)
                + "."
            )
        return _reply(thread, code, body, issue=issue)
    code = language_code(language)
    if first_contact:
        # The recognizer is English-only. Do not guess a different language.
        if code != "en":
            return PressureOutcome(reason_code="policy_language_unsupported")
        issue = Issue(product="paddle-board", problem="slow-leak")
        return _reply(
            thread,
            code,
            "A loss of 1 to 2 PSI overnight is normal when the air cools. "
            "If you suspect a leak, check the valve.\n\n" + valve_guidance(code),
            issue=issue,
            step=resolve_issue(issue),
        )
    if code != "en":
        # The direct measured-question recognizer is English-only.
        return None
    value = format(loss.normalize(), "f")
    return _reply(
        thread,
        code,
        f"The reported drop of {value} PSI is within the normal range of 1 to 2 PSI overnight when the air cools. The recommended inflation range is 12 to 15 PSI. This reported change alone does not establish a leak.",
    )
