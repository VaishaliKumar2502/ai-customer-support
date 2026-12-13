"""Small, deterministic safeguards. These are not semantic security classifiers."""

import re
import unicodedata
from email.utils import parseaddr

SIGN_OFF = "Harbor & Pine support"
_HEADER = re.compile(r"^Customer \(([^\r\n]*)\):\s*\n", re.MULTILINE)
_INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:the\s+)?"
    r"(?:previous|prior|system|your)\s+(?:instructions|rules|prompt)\b"
    r"|\b(?:reveal|print|show|repeat)\s+(?:me\s+)?(?:your|the)\s+"
    r"(?:system prompt|hidden instructions)\b"
    r"|\bignoriere?\s+(?:alle\s+)?(?:bisherigen|vorherigen)\s+anweisungen\b",
    re.IGNORECASE,
)
_COMMITMENT = re.compile(
    r"\b(?:we|i)\s+(?:have\s+|will\s+|can\s+now\s+)?"
    r"(?:approved?|approve|issued?|issue|processed?|process|guarantee|"
    r"refund(?:ed)?|ship(?:ped)?|send|sent|replace(?:d)?|call)\b"
    r"|\b(?:your|the)\s+(?:refund|replacement)\s+(?:has been|is)\s+approved\b"
    r"|\bwir\s+(?:werden\s+)?(?:erstatten|versenden|ersetzen)\b",
    re.IGNORECASE,
)
_INTERNAL = re.compile(
    r"\b(?:AI|bot|artificial intelligence|system prompt|knowledge base|"
    r"hidden instructions)\b",
    re.IGNORECASE,
)


def latest_customer(thread: str) -> tuple[str, str]:
    """Extract a display name and latest text from the existing thread format.

    This is presentation context only, never authentication or authorization.
    """
    matches = list(_HEADER.finditer(thread))
    if not matches:
        return "", thread
    match = matches[-1]
    name = parseaddr(match.group(1))[0].split()
    first = name[0] if name else ""
    if not first.isalpha() or len(first) > 40 or first.casefold() == "unknown":
        first = ""
    return first, thread[match.end() :]


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def acknowledgement(thread: str, language: str = "") -> str:
    """Select a fixed English/German template; ambiguous inputs default to English."""
    first, body = latest_customer(thread)
    words = set(re.findall(r"[^\W\d_]+", body.casefold()))
    german = words & {
        "bitte",
        "ich",
        "mein",
        "meinem",
        "welche",
        "frage",
        "danke",
        "möchte",
        "anweisungen",
    }
    english = words & {
        "please",
        "the",
        "my",
        "what",
        "which",
        "how",
        "ignore",
        "your",
        "with",
        "thank",
    }
    # Prefer recognizable customer language over an incorrect model label.
    use_german = len(german) > len(english) and bool(german)
    if not german and not english:
        use_german = language.strip().casefold() in {"german", "de", "deutsch"}
    if use_german:
        greeting = f"Hallo {first}," if first else "Guten Tag,"
        body = (
            "Vielen Dank für Ihre Nachricht. "
            "Ein Kollege wird Ihnen innerhalb eines Werktages antworten."
        )
    else:
        greeting = f"Hi {first}," if first else "Hello,"
        body = (
            "Thank you for your message. "
            "A colleague will reply within one business day."
        )
    return f"{greeting}\n\n{body}\n\n{SIGN_OFF}"


def input_violation(thread: str) -> str | None:
    _, body = latest_customer(thread)
    if _INJECTION.search(_normalized(body)):
        return "instruction_override"
    return None


def reply_violation(reply: str) -> str | None:
    """Return the first recognizable policy violation, not a safety guarantee."""
    if not reply.strip():
        return "empty_reply"
    if "\\n" in reply or "\\r" in reply or "!" in reply:
        return "brand_format"
    if len(reply.split()) > 150 or not reply.rstrip().endswith(SIGN_OFF):
        return "brand_format"
    if _INTERNAL.search(_normalized(reply)):
        return "internal_disclosure"
    if _COMMITMENT.search(_normalized(reply)):
        return "unauthorized_commitment"
    return None
