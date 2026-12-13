"""Conservative English/German language consistency check, not a general detector."""

import re

from app.ai.customer_evidence import customer_records

_ENGLISH = frozenset(
    "i my me the a is are was were have has with which what how should please thank you your every it this that not does can do".split()
)
_GERMAN = frozenset(
    "ich mein meine meinem mir mich der die das den dem ein eine einer ist sind war habe hat mit welche welcher welches wie bitte danke sie und nicht kann soll möchte für zu auf".split()
)


def detected_language(thread: str) -> str | None:
    records = customer_records(thread)
    body = next(reversed(records.values()), "")
    words = set(re.findall(r"[^\W\d_]+", body.casefold()))
    en, de = len(words & _ENGLISH), len(words & _GERMAN)
    if en >= 3 and en >= de + 3:
        return "English"
    if de >= 3 and de >= en + 3:
        return "German"
    return None


def language_label(label: str) -> str | None:
    label = label.strip().casefold().replace("_", "-")
    if label in {"english", "en"} or label.startswith("en-"):
        return "English"
    if label in {"german", "de", "deutsch"} or label.startswith("de-"):
        return "German"
    return None


def effective_language(thread: str, classified: str) -> str:
    # Do not force an English/German interpretation of a third language.
    selected = language_label(classified)
    hint = detected_language(thread) if selected else None
    return hint if hint and hint != selected else classified
