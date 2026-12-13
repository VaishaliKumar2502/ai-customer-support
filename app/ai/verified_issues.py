"""Application-owned facts for narrow, explicit product claims.

Only complete, recognized customer statements are accepted. Other wording,
mixed requests and uncertain claims remain on the existing planning path.
This is not a general natural-language or authorization system.
"""

import hashlib
import re
from dataclasses import dataclass

from app.ai.answer_plan import SupportOutcome
from app.ai.customer_evidence import customer_records, explicit_orders, explicit_parts
from app.ai.policy_answers import APPROVED_SECTION_SHA256, language_code
from app.ai.pressure_policy import stated_board_sizes
from app.ai.rules import resolve_issue
from app.ai.schemas import Issue
from app.ai.security import SIGN_OFF, latest_customer, reply_violation

# Frozen, reviewed shelving section from knowledge-v1, including part mapping.
_SHELVING_SHA256 = "d66170853690297edff1e1aac5a1be3dd4b00adff956a28289f9969376fb8772"
_MODEL = r"HP-(?:S3|S5|C4|C9)"
_NUMBERS = r"\d{1,2}(?:\s*(?:,\s*(?:and\s+)?|and\s+)\d{1,2})*"
_COUNT = {
    word: i
    for i, word in enumerate("one two three four five six seven eight nine".split(), 1)
}
_PANEL = re.compile(
    rf"(?:(?P<count>{'|'.join(_COUNT)}|\d{{1,2}})\s+)?panels?\s+"
    rf"(?P<numbers>{_NUMBERS})\s+(?:on|of|from)\s+my\s+"
    rf"(?P<model>{_MODEL})(?:\s+(?:bookcase|shelf|shelving unit|cube unit))?\s+"
    r"(?:arrived|is|are|was|were)\s+(?:cracked|damaged|broken)",
    re.I,
)
_ACCESSORY = r"(?:pump|paddle|fin|leash|valve wrench|carry bag)"
_BOARD = r"(?:(?:inflatable |paddle |SUP )?board|(?:10|12)\s*['’′]\s*6[\"”″]?\s*board|11\s*(?:['’′]|feet|ft)\s*board)"
_MISSING_ACCESSORY = re.compile(
    rf"(?:(?:the|my)\s+{_ACCESSORY}\s+(?:was|is)\s+missing\s+from\s+my\s+{_BOARD}"
    rf"|my\s+{_BOARD}\s+arrived\s+without\s+(?:the|a|my)\s+{_ACCESSORY})",
    re.I,
)
_MISSING_HARDWARE = re.compile(
    rf"(?:my\s+(?P<model1>{_MODEL})(?:\s+(?:bookcase|shelf|cube unit))?\s+arrived\s+without\s+(?:the\s+)?(?:screws|hardware|cam locks|dowels)"
    rf"|(?:the\s+)?(?:screws|hardware|cam locks|dowels)\s+(?:are|were)\s+missing\s+from\s+my\s+(?P<model2>{_MODEL})(?:\s+(?:bookcase|shelf|cube unit))?)",
    re.I,
)
_ORDER = re.compile(r"order(?:\s+(?:number|id))?\s*[:#]?\s*\d{3}-\d{7}-\d{7}", re.I)
_MISSING_ORDER = re.compile(
    r"i\s+(?:have not|haven't|cannot|can't|could not|couldn't)\s+"
    r"(?:located|found|find|locate|got|gotten)\s+(?:my\s+)?(?:actual\s+)?order number(?:\s+yet)?",
    re.I,
)
_QUESTION = re.compile(
    r"(?:what (?:details|information) do you need|what (?:happens next|should i do|now)|how (?:can|should) i proceed)",
    re.I,
)
_SIZE = re.compile(
    rf"my\s+{_BOARD}\s+is\s+(?:11\s*(?:feet|ft)|(?:10|12)\s*['’′]\s*6[\"”″]?)", re.I
)


@dataclass(frozen=True)
class VerifiedClaim:
    issue: Issue
    model_or_size_known: bool
    conflict: bool = False


def _sentences(text: str) -> list[tuple[str, bool]]:
    return [
        (part.strip().rstrip(".?!").strip(), part.strip().endswith("?"))
        for part in re.split(r"(?<=[.!?])\s+|\n+", text.strip())
        if part.strip()
    ]


def _parse_claim(statement: str) -> VerifiedClaim | None:
    if match := _PANEL.fullmatch(statement):
        model = match.group("model").upper()
        numbers = [int(n) for n in re.findall(r"\d+", match.group("numbers"))]
        count = match.group("count")
        declared = (
            (int(count) if count.isdigit() else _COUNT[count.lower()])
            if count
            else len(numbers)
        )
        parts = [f"{model}-{n:02d}" for n in numbers]
        conflict = (
            declared != len(numbers)
            or len(set(numbers)) != len(numbers)
            or not explicit_parts(statement, parts)
        )
        return VerifiedClaim(
            Issue(
                product="shelving",
                problem="damaged-panels",
                part_numbers=parts if not conflict else [],
            ),
            True,
            conflict,
        )
    if _MISSING_ACCESSORY.fullmatch(statement):
        return VerifiedClaim(
            Issue(product="paddle-board", problem="missing-accessory"),
            bool(stated_board_sizes(statement)),
        )
    if _MISSING_HARDWARE.fullmatch(statement):
        return VerifiedClaim(
            Issue(product="shelving", problem="missing-hardware"), True
        )
    return None


def verified_claim(thread: str) -> VerifiedClaim | None:
    """Require one explicit fault and only recognized follow-up/detail clauses.

    Customer role records exclude support examples. A multi-message direct path
    is limited to clarification of a missing order; never infer a shipment from
    historical context alone. Conflicts produce no proposed action.
    """
    messages = list(customer_records(thread).values())
    claims = []
    order_missing = False
    orders = set()
    sizes = set()
    latest_clarification = False
    for index, message in enumerate(messages):
        for statement, question in _sentences(message):
            statement = re.sub(r"^(?:hi|hello),\s*", "", statement, flags=re.I)
            if question:
                if not _QUESTION.fullmatch(statement):
                    return None
                if index == len(messages) - 1:
                    latest_clarification = True
            elif claim := _parse_claim(statement):
                claims.append(claim)
                sizes.update(stated_board_sizes(statement))
            elif _ORDER.fullmatch(statement):
                orders.update(explicit_orders(statement))
            elif _MISSING_ORDER.fullmatch(statement):
                order_missing = True
                if index == len(messages) - 1:
                    latest_clarification = True
            elif _SIZE.fullmatch(statement):
                sizes.update(stated_board_sizes(statement))
            else:
                return None
    if len(claims) != 1:
        return None
    if len(messages) > 1 and not (latest_clarification and order_missing):
        return None
    claim = claims[0]
    conflict = (
        claim.conflict
        or len(orders) > 1
        or len(sizes) > 1
        or (bool(orders) and order_missing)
    )
    issue = claim.issue.model_copy(
        update={
            "order_number": next(iter(orders))
            if len(orders) == 1 and not conflict
            else None
        }
    )
    return VerifiedClaim(issue, claim.model_or_size_known or bool(sizes), conflict)


def verified_issue_outcome(
    thread: str, section: str, exposed: dict[str, str], language: str
) -> SupportOutcome | None:
    """Use existing business rules, not model-created identifiers or intent labels."""
    claim = verified_claim(thread)
    if claim is None:
        return None

    def handoff(
        code: str, *, issue: Issue | None = None, step: str | None = None
    ) -> SupportOutcome:
        return SupportOutcome(
            action="escalate",
            reply="",
            reasoning=code,
            enough_information=True,
            promises_an_action=False,
            issue=issue,
            approved_step=step,
            reason_code=code,
        )

    issue = claim.issue
    required_section = {"paddle-board": "paddle-boards", "shelving": "shelving"}[
        issue.product
    ]
    if section != required_section:
        return handoff("verified_issue_section_mismatch")
    hashes = {
        key: value
        for key, value in APPROVED_SECTION_SHA256.items()
        if key in {"brand-and-tone", "escalation-rules", section}
    }
    if section == "shelving":
        hashes[section] = _SHELVING_SHA256
    if any(
        hashlib.sha256(exposed.get(key, "").encode()).hexdigest() != digest
        for key, digest in hashes.items()
    ):
        return handoff("policy_revision_unapproved")
    if claim.conflict:
        return handoff("verified_issue_conflicting_facts")
    if issue.order_number:
        if not claim.model_or_size_known:
            # Existing Issue does not contain a size/model field. Never bypass
            # the downstream business-rule invariant or propose without it.
            return handoff("verified_issue_product_details_missing")
        return handoff("business_rule", issue=issue, step=resolve_issue(issue))
    code = language_code(language)
    if code is None:
        return handoff("policy_language_unsupported")
    first, _ = latest_customer(thread)
    if code == "de":
        greeting = f"Hallo {first}," if first else "Guten Tag,"
        missing = "Ihre Bestellnummer"
        if not claim.model_or_size_known:
            missing += " und die Boardgröße"
        body = f"Bitte teilen Sie uns noch {missing} mit, damit ein Kollege den nächsten Schritt prüfen kann."
    else:
        greeting = f"Hi {first}," if first else "Hello,"
        missing = "your order number"
        if not claim.model_or_size_known:
            missing += " and board size"
        body = f"Please provide {missing} so a colleague can review the next step."
    reply = f"{greeting}\n\n{body}\n\n{SIGN_OFF}"
    if reply_violation(reply):
        return handoff("controlled_answer_policy_violation")
    return SupportOutcome(
        action="reply",
        reply=reply,
        reasoning="Application-owned explicit product issue",
        enough_information=True,
        promises_an_action=False,
        issue=issue,
        approved_step=resolve_issue(issue),
        reason_code="approved_policy_answer",
    )
