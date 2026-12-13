"""Request-local references and bounded extraction from customer-role text.

The formatted thread is not an authenticated message envelope. These checks do
not establish the truth of a customer's claim or general semantic entailment.
"""

import re
from decimal import Decimal

_ROLE = re.compile(
    r"^(Customer|Harbor & Pine support) \([^\r\n]*\):[ \t]*\n", re.MULTILINE
)
_ORDER = re.compile(
    r"\border(?:\s+(?:number|id))?\s*[:#]?\s*(\d{3}-\d{7}-\d{7})(?![\w-])", re.I
)


def customer_records(thread: str) -> dict[str, str]:
    matches = list(_ROLE.finditer(thread))
    bodies = (
        [thread]
        if not matches
        else [
            thread[
                match.end() : matches[i + 1].start()
                if i + 1 < len(matches)
                else len(thread)
            ]
            for i, match in enumerate(matches)
            if match.group(1) == "Customer"
        ]
    )
    return {f"C{i}": body.strip() for i, body in enumerate(bodies, 1) if body.strip()}


def customer_text(thread: str) -> str:
    return "\n\n".join(customer_records(thread).values())


def explicit_orders(text: str) -> set[str]:
    return {
        number
        for clause in _clauses(text)
        if not re.search(r"\b(?:example|not my|sample|hypothetical)\b", clause, re.I)
        for number in _ORDER.findall(clause)
    }


# Restrict the age to a delivery-related clause, not every time mention.
_AGE = re.compile(
    r"\b(?:arrived|delivered|delivery\s+was|received\b[^.!?\n]{0,45}?)"
    r"\s+(\d{1,5})\s+(day|days|week|weeks)\s+ago\b",
    re.I,
)
_UNCERTAIN = re.compile(
    r"\b(?:not|never|if|might|maybe|about|approximately|around|roughly|perhaps|"
    r"would|could|instead|rather|example|suppose|between|up to)\b",
    re.I,
)


def _clauses(text: str) -> list[str]:
    # Avoid splitting decimal numbers. No sentence segmentation claim is made.
    return re.split(r"(?<!\d)[.!?]|[.!?](?!\d)|\n+", text)


def delivery_ages(text: str) -> set[int]:
    ages: set[int] = set()
    for clause in _clauses(text):
        if _UNCERTAIN.search(clause):
            continue
        for value, unit in _AGE.findall(clause):
            ages.add(int(value) * (7 if unit.lower().startswith("week") else 1))
    return ages


def explicit_age(text: str, age: int) -> bool:
    return delivery_ages(text) == {age}


_VALVE_DONE = re.compile(
    r"\bi\s+(?:have\s+)?(?:did|performed|completed)\s+(?:the\s+)?valve check\b"
    r"|\bi\s+(?:have\s+)?checked\s+the\s+valve\b",
    re.I,
)
_VALVE_UNCERTAIN = re.compile(
    r"\b(?:not|never|haven't|didn't|if|should|will|can|would|could|example)\b", re.I
)


def explicit_valve_completion(text: str) -> bool:
    # Conservative: ambiguity in a valve-related clause defeats this assertion.
    valve_clauses = [c for c in _clauses(text) if re.search(r"\bvalve\b", c, re.I)]
    return (
        bool(valve_clauses)
        and any(_VALVE_DONE.search(c) for c in valve_clauses)
        and not any(_VALVE_UNCERTAIN.search(c) for c in valve_clauses)
    )


# Current reviewed shelving catalogue. The resulting actions are proposals
# for human review, not automatic authorization or inventory verification.
_PANEL_LIMITS = {"HP-S3": 6, "HP-S5": 9, "HP-C4": 7, "HP-C9": 9}


def canonical_panel_parts(text: str) -> set[str] | None:
    """Build canonical IDs from a single model and explicit panel numbers.

    No inferred ranges or guessed identifiers. This checks representation, not
    whether every referenced panel is actually damaged.
    """
    models = set(re.findall(r"\bHP-(?:S3|S5|C4|C9)\b", text.upper()))
    if len(models) != 1:
        return None
    model = next(iter(models))
    numbers = {
        int(n) for n in re.findall(rf"\b{model}-(\d{{1,2}})(?![\w-])", text.upper())
    }
    for match in re.finditer(
        r"\bpanels?\s+(\d+(?:\s*(?:,\s*(?:and\s+)?|and\s+)\d+)*)", text, re.I
    ):
        if re.match(r"\s*(?:[-–/]|to\b|through\b)\s*\d", text[match.end() :], re.I):
            return None
        numbers.update(int(n) for n in re.findall(r"\d+", match.group(1)))
    if not numbers or any(not 1 <= n <= _PANEL_LIMITS[model] for n in numbers):
        return None
    return {f"{model}-{n:02d}" for n in numbers}


def explicit_parts(text: str, parts: list[str]) -> bool:
    expected = canonical_panel_parts(text)
    return expected is not None and set(parts) == expected


def normalize_panel_aliases(
    parts: list[str], source: str, text: str
) -> list[str] | None:
    """Normalize only a complete, equivalent list backed by both sources.

    Unknown, wrong-model, missing or additional identifiers stay invalid.
    """
    expected = canonical_panel_parts(source)
    if not expected or expected != canonical_panel_parts(text):
        return None
    model = next(iter(expected)).rsplit("-", 1)[0]
    normalized = []
    for value in parts:
        match = re.fullmatch(rf"(?:{model}-)?(\d{{1,2}})", value.strip(), re.I)
        if match is None:
            return None
        normalized.append(f"{model}-{int(match.group(1)):02d}")
    if len(normalized) != len(set(normalized)) or set(normalized) != expected:
        return None
    return normalized


_WEIGHT = re.compile(
    r"(?<![\w.,+\-])(\d{1,3}(?:[.,]\d{1,2})?)\s*(?:kg|kilograms?|kilogramm)\b", re.I
)
_ANY_WEIGHT = re.compile(
    r"\d[\d.,]*\s*(?:kg|kilograms?|kilogramm|kilos?|lbs?|pounds?|pfund)\b", re.I
)
_TOTAL_PREFIX = re.compile(
    r"\b(?:combined\s+(?:weight|load)|total\s+(?:weight|load)|"
    r"(?:body|rider|body weight)\s+(?:plus|and)\s+(?:gear|equipment)|gesamtgewicht)\b",
    re.I,
)
_TOTAL_SUFFIX = re.compile(
    r"^\s*(?:in\s+total|total|including\s+(?:my\s+|all\s+)?(?:gear|equipment)|einschließlich\s+ausrüstung)\b",
    re.I,
)


def stated_combined_kg(text: str) -> Decimal | None:
    """Only personalize a single explicit combined load, not an inferred total."""
    if len(_ANY_WEIGHT.findall(text)) != 1:
        return None
    for clause in _clauses(text):
        match = _WEIGHT.search(clause)
        if (
            not match
            or _UNCERTAIN.search(clause)
            or re.search(
                r"\b(?:ohne|nicht|etwa|circa|wenn|minus|or|oder)\b", clause, re.I
            )
        ):
            continue
        before, after = clause[: match.start()], clause[match.end() :]
        if re.search(r"\d\s*(?:-|–|to|bis)\s*$", before) or re.search(
            r"^\s*(?:-|–|to|bis)\s*\d", after
        ):
            continue
        if _TOTAL_PREFIX.search(before) or _TOTAL_SUFFIX.search(after):
            value = Decimal(match.group(1).replace(",", "."))
            if value > 0:
                return value
    return None


_PRESSURE = re.compile(
    r"\b(?:still\s+(?:loses?|losing)|continues?\s+to\s+lose)\s+(?:about\s+)?(\d+(?:\.\d+)?)\s*PSI\s+"
    r"(?:in\s+24\s+hours?|per\s+24\s+hours?|(?:a|per)\s+day)\b",
    re.I,
)


def confirmed_pressure_threshold(text: str) -> bool:
    """Require a clear loss above two PSI per day; not a leak diagnosis."""
    values = {
        Decimal(m)
        for clause in _clauses(text)
        if not re.search(
            r"\b(?:not|never|if|before|would|could|example)\b", clause, re.I
        )
        for m in _PRESSURE.findall(clause)
    }
    return len(values) == 1 and next(iter(values)) > 2
