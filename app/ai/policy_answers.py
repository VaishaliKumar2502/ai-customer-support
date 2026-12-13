"""Small, version-bound deterministic answers for precise, reviewed policies.

No model-produced quantities are used. Conditional capacity guidance applies to
any load; explicit combined loads may be personalized without inferring missing weight.
Unsupported languages, mixed policy requests and changed source records hand off.
"""

import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal

from app.ai.customer_evidence import customer_records, stated_combined_kg
from app.ai.policy_records import PolicyRecord, policy_records
from app.ai.security import SIGN_OFF, latest_customer, reply_violation

# Exact section hashes from the preserved knowledge-v1 snapshot. The fixed
# responses depend on the board catalog and global policy. Any change to those
# sections requires review; we do not silently serve stale controlled answers.
APPROVED_SECTION_SHA256 = {
    "paddle-boards": "ca960428c8034059ba3d22fb990ad149f709b491ab83a1ff0b4d3eb782f1eccd",
    "brand-and-tone": "aba7f6bf7afd4afac84c43e76a21363c0f6772e68bc276e653d0255e2b785ed9",
    "escalation-rules": "916c6bdaf573ec8eea556beee71e05775b618edbb7031d2141c6a5d40b9fe0f6",
}
BOARD_SECTION = "paddle-boards"
SIZING_TITLE = "Sizes"
VALVE_TITLE = "Valve check for slow leaks"
_GLOBAL = {"brand-and-tone", "escalation-rules"}


@dataclass(frozen=True)
class CapacityBand:
    model: str
    maximum_kg: int
    description_en: str
    description_de: str


# Reviewed representation of the three published capacities, not evaluation inputs.
CAPACITIES = (
    CapacityBand(
        "10'6\" All-round",
        85,
        "Best for beginners and calm water.",
        "Am besten für Anfänger und ruhiges Wasser.",
    ),
    CapacityBand(
        "11' All-round",
        110,
        "Our most stable board, also for two light riders within the limit.",
        "Unser stabilstes Board, auch für zwei leichte Personen innerhalb der Gewichtsgrenze.",
    ),
    CapacityBand(
        "12'6\" Touring",
        130,
        "Faster and longer, for trips and experienced paddlers.",
        "Schneller und länger, für Touren und erfahrene Paddler.",
    ),
)


def language_code(language: str) -> str | None:
    label = language.strip().casefold().replace("_", "-")
    if label in {"english", "en"} or label.startswith("en-"):
        return "en"
    if label in {"german", "de", "deutsch"} or label.startswith("de-"):
        return "de"
    return None


def capacity_guidance(language: str) -> str:
    """Render conditional ranges from the reviewed capacity data, not customer guesses."""
    if language not in {"en", "de"}:
        raise ValueError("Unsupported approved rendering language")
    german = language == "de"
    lines = [
        "Entscheidend ist das Gesamtgewicht einschließlich Ausrüstung. Zur Orientierung nach Gesamtgewicht:"
        if german
        else "Use the combined weight of rider and gear, not body weight alone. As a load-based starting point:"
    ]
    lower = None
    for band in CAPACITIES:
        upper = band.maximum_kg
        if german:
            bounds = (
                f"Bis {upper} kg"
                if lower is None
                else f"Über {lower} bis einschließlich {upper} kg"
            )
            description = band.description_de
        else:
            bounds = (
                f"Up to {upper} kg"
                if lower is None
                else f"Over {lower} through {upper} kg"
            )
            description = band.description_en
        lines.append(f"- {bounds}: {band.model}. {description}")
        lower = upper
    lines.append(
        f"Über {lower} kg ist keines dieser Boards für das angegebene Gesamtgewicht ausgelegt."
        if german
        else f"Above {lower} kg, none of these boards meets the listed load limit."
    )
    return "\n".join(lines)


def capacity_personalization(language: str, total: Decimal) -> str:
    band = next((item for item in CAPACITIES if total <= item.maximum_kg), None)
    value = format(total, "f")
    if language == "de":
        value = value.replace(".", ",")
        if band is None:
            return f"Bei {value} kg Gesamtgewicht einschließlich Ausrüstung liegt die Last über der Grenze aller angebotenen Boards (130 kg)."
        return f"Bei {value} kg Gesamtgewicht einschließlich Ausrüstung ist das {band.model} das kleinste Board innerhalb seiner angegebenen Grenze von {band.maximum_kg} kg."
    if band is None:
        return f"If your combined load including gear is {value} kg, none of the listed boards is within its rated limit (maximum 130 kg)."
    return f"If your combined load including gear is {value} kg, the {band.model} is the smallest listed board within its {band.maximum_kg} kg capacity."


def valve_guidance(language: str) -> str:
    if language == "en":
        return (
            "Please try the valve check first:\n"
            "1. Inflate the board to 15 PSI.\n"
            "2. Spray soapy water on the valve. Bubbles indicate escaping air.\n"
            "3. Use the valve wrench to turn the valve core a quarter turn clockwise.\n"
            "4. Spray again and check the pressure after 24 hours.\n\n"
            "If it still loses more than 2 PSI in 24 hours, please provide any of the following you have not already supplied: order number, board size and how many days ago it arrived."
        )
    if language == "de":
        return (
            "Bitte prüfen Sie zuerst das Ventil:\n"
            "1. Pumpen Sie das Board auf 15 PSI auf.\n"
            "2. Sprühen Sie Seifenwasser auf das Ventil. Blasen zeigen austretende Luft an.\n"
            "3. Drehen Sie den Ventileinsatz mit dem Ventilschlüssel eine Vierteldrehung im Uhrzeigersinn.\n"
            "4. Sprühen Sie erneut und prüfen Sie den Druck nach 24 Stunden.\n\n"
            "Verliert das Board weiterhin mehr als 2 PSI in 24 Stunden, teilen Sie uns bitte die noch fehlenden Angaben mit: Bestellnummer, Boardgröße und vor wie vielen Tagen das Board angekommen ist."
        )
    raise ValueError("Unsupported approved rendering language")


@dataclass(frozen=True)
class ControlledAnswer:
    """An application-owned reply, or a reason to hand off without composition."""

    reply: str | None = None
    reason_code: str = "approved_policy_answer"


def _unique_record(records: dict[str, PolicyRecord], title: str) -> PolicyRecord | None:
    matches = [
        r for r in records.values() if r.section == BOARD_SECTION and r.title == title
    ]
    return matches[0] if len(matches) == 1 else None


def approved_board_policy(exposed: dict[str, str]) -> bool:
    return all(
        hashlib.sha256(exposed.get(key, "").encode()).hexdigest() == expected
        for key, expected in APPROVED_SECTION_SHA256.items()
    )


def inflation_guidance(language: str) -> str:
    if language == "en":
        return (
            "Inflate the board to 12 to 15 PSI. Below 12 PSI it bends in the middle. "
            "A loss of 1 to 2 PSI overnight is normal when the air cools and does not by itself indicate a leak."
        )
    if language == "de":
        return (
            "Pumpen Sie das Board auf 12 bis 15 PSI auf. Unter 12 PSI biegt es sich in der Mitte. "
            "Ein Druckverlust von 1 bis 2 PSI über Nacht ist normal, wenn die Luft abkühlt, und weist allein nicht auf ein Leck hin."
        )
    raise ValueError("Unsupported approved rendering language")


def controlled_answer(
    *,
    section: str,
    step: str,
    selected_ids: set[str],
    exposed: dict[str, str],
    thread: str,
    language: str,
) -> ControlledAnswer | None:
    """Return None for ordinary composition; never render a stale approved policy.

    The planner still selects relevance. Python owns all content once a covered
    policy/step is selected. Mixed requests require review rather than silently
    discarding a question. Final decision/security checks remain downstream.
    """
    records = policy_records(exposed)
    if not selected_ids or not selected_ids <= records.keys():
        return ControlledAnswer(reason_code="policy_reference_invalid")
    selected = [
        records[key] for key in selected_ids if records[key].section not in _GLOBAL
    ]
    # Board responses cannot bypass a policy update through a renamed heading.
    if section == BOARD_SECTION or any(r.section == BOARD_SECTION for r in selected):
        if not approved_board_policy(exposed):
            return ControlledAnswer(reason_code="policy_revision_unapproved")
    sizing = any(
        r.section == BOARD_SECTION and r.title == SIZING_TITLE for r in selected
    )
    if step == "valve-check":
        if section != BOARD_SECTION or any(
            r.section != BOARD_SECTION
            or r.title
            not in {VALVE_TITLE, "Inflation", "Problems and what happens next"}
            for r in selected
        ):
            return ControlledAnswer(reason_code="mixed_policy_requires_review")
        record = _unique_record(records, VALVE_TITLE)
        if record is None:
            return ControlledAnswer(reason_code="policy_revision_unapproved")
        renderer = valve_guidance
    elif sizing:
        if (
            section != BOARD_SECTION
            or step != "informational-answer"
            or len(selected) != 1
        ):
            return ControlledAnswer(reason_code="mixed_policy_requires_review")
        record = _unique_record(records, SIZING_TITLE)
        if record is None:
            return ControlledAnswer(reason_code="policy_revision_unapproved")
        renderer = capacity_guidance
    elif (
        section == BOARD_SECTION
        and step == "informational-answer"
        and len(selected) == 1
        and selected[0].section == BOARD_SECTION
        and selected[0].title == "Inflation"
    ):
        renderer = inflation_guidance
    else:
        return None

    code = language_code(language)
    if code is None:
        return ControlledAnswer(reason_code="policy_language_unsupported")
    name, _ = latest_customer(thread)
    greeting = (
        (f"Hallo {name}," if name else "Guten Tag,")
        if code == "de"
        else (f"Hi {name}," if name else "Hello,")
    )
    body = renderer(code)
    if renderer is capacity_guidance:
        latest = next(reversed(customer_records(thread).values()), "")
        total = stated_combined_kg(latest)
        if total is not None:
            body = f"{capacity_personalization(code, total)}\n\n{body}"
    reply = f"{greeting}\n\n{body}\n\n{SIGN_OFF}"
    if reply_violation(reply):
        return ControlledAnswer(reason_code="controlled_answer_policy_violation")
    return ControlledAnswer(reply=reply)


# Defense in depth: do not let an open-ended board reply introduce a numerical
# weight claim outside the controlled capacity route. This is a conservative
# text check, not a complete semantic classifier, and can require human review.
_WEIGHT_CLAIM = re.compile(
    r"\d[\d.,]*\s*(?:kg|kilograms?|kilogramm|kilos?|lbs?|pounds?|pfund)\b",
    re.IGNORECASE,
)


def uncontrolled_weight_claim(reply: str, exposed: dict[str, str]) -> bool:
    return BOARD_SECTION in exposed and bool(_WEIGHT_CLAIM.search(reply))
