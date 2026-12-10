"""Explicit, read-only export of knowledge sections; no customer records."""

import argparse
import hashlib
import json
import os
from pathlib import Path


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


def sections_from_rows(rows: list[dict]) -> dict[str, str]:
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(row["section"], []).append(
            f"## {row['title']}\n{row['content']}"
        )
    return {section: "\n\n".join(entries) for section, entries in grouped.items()}


def save_new(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Never overwrite an existing report or expose it through default permissions.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")


def read_json(path: Path) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"Invalid JSON constant: {value}")

    result = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique,
        parse_constant=invalid_constant,
    )
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object")
    return result


def load_live_sections() -> dict[str, str]:
    from app import db

    with db.connect() as conn, conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        rows = conn.execute(
            "SELECT section, title, content FROM public.knowledge_base ORDER BY id"
        ).fetchall()
    sections = sections_from_rows(rows)
    if not sections:
        raise ValueError("Knowledge base is empty")
    return sections


def validate_snapshot(snapshot: dict) -> dict[str, str]:
    sections = snapshot["sections"]
    if not isinstance(sections, dict) or not sections:
        raise ValueError("Empty snapshot")
    if not all(
        isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
        for k, v in sections.items()
    ):
        raise ValueError("Invalid snapshot sections")
    if snapshot["sha256"] != digest(sections):
        raise ValueError("Snapshot hash mismatch")
    return sections


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--read-database", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sections = load_live_sections()
    save_new(args.output, {"sections": sections, "sha256": digest(sections)})
    print(digest(sections))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
