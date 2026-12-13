"""Request-scoped references with application-owned source identities."""

import hashlib
import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PolicyRecord:
    policy_id: str
    source_id: str
    section: str
    title: str
    content: str


def policy_records(sections: dict[str, str]) -> dict[str, PolicyRecord]:
    """Keep complete heading blocks, including conditions and follow-up.

    Short references are stable within a frozen request, even when another
    section is exposed. They are not reusable across snapshots. The application
    separately binds each block to its SHA-256 content identity.
    """
    result: dict[str, PolicyRecord] = {}
    for section, text in sorted(sections.items()):
        blocks = [b.strip() for b in re.split(r"(?m)(?=^## )", text) if b.strip()]
        for index, block in enumerate(blocks, 1):
            title = block.split("\n", 1)[0][3:] if block.startswith("## ") else section
            identity = json.dumps(
                [section, block], ensure_ascii=False, separators=(",", ":")
            )
            source_id = hashlib.sha256(identity.encode()).hexdigest()
            policy_id = f"{section}:{index}"
            result[policy_id] = PolicyRecord(
                policy_id, source_id, section, title, block
            )
    return result


def catalog(sections: dict[str, str]) -> list[dict[str, str]]:
    """The model copies only short references, not source hashes or quotations."""
    return [
        {
            "policy_id": r.policy_id,
            "section": r.section,
            "title": r.title,
            "content": r.content,
        }
        for r in policy_records(sections).values()
    ]
