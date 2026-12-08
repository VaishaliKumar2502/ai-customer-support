
# %% 1. Setup

import sys
import logging
from pathlib import Path

import nest_asyncio
from dotenv import load_dotenv

current = Path.cwd()

for folder in [current, *current.parents]:
    if (folder / "app").is_dir():
        project_root = folder
        break
else:
    raise RuntimeError("Project root not found")

sys.path.insert(0, str(project_root))
load_dotenv(project_root / ".env", override=True)

nest_asyncio.apply()

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s %(name)s: %(message)s"
)

from app import db
from app.config import settings
from app.ai.classifier import classify
from app.ai.agent import write_reply
from app.ai.rules import resolve_issue, CUSTOMER_STEPS
from app.ai.decide import decide

print("Classifier:", settings.classifier_model)
print("Agent:", settings.agent_model)


# %% 2. Customer question

question = "My board loses air overnight. Help me."


# %% 3. Check knowledge base

sections = db.list_sections()

print("Available sections:", sections)

for section in [
    "brand-and-tone",
    "escalation-rules",
    "paddle-boards"
]:
    entries = db.get_section(section)

    print(f"\nSection: {section}")
    print(f"Number of entries: {len(entries)}")

    for entry in entries:
        print(entry["title"])
        print(entry["content"])


# %% 4. Test classifier

classification = classify(question)

print("CLASSIFICATION OUTPUT:")
print(classification.model_dump_json(indent=2))


# %% 5. Test support agent

# Diagnostic call even if classifier escalates.
# This does not send an email.
answer = write_reply(question, classification.section)

print("SUPPORT AGENT OUTPUT:")
print(answer.model_dump_json(indent=2))


# %% 6. Test Python business rules

if answer.issue:
    step = resolve_issue(answer.issue)

    print("Extracted issue:")
    print(answer.issue.model_dump_json(indent=2))

    print("Next step:", step)
    print("Customer steps:", CUSTOMER_STEPS)
    print("Can reply:", step in CUSTOMER_STEPS)
else:
    print("No issue extracted")


# %% 7. Test complete AI pipeline

decision = decide(question)

print("FINAL DECISION:")
print(decision.model_dump_json(indent=2))

# %% Test business rules independently

from app.ai.schemas import Issue
from app.ai.rules import resolve_issue

issue = Issue(
    product="paddle-board",
    problem="slow-leak",
    order_number=None,
    days_since_delivery=None,
    valve_checked=False
)

result = resolve_issue(issue)

print("Next step:", result)

assert result == "valve-check"

print("TEST PASSED")


# %% Test all slow-leak business rules

from app.ai.schemas import Issue
from app.ai.rules import resolve_issue

test_cases = [
    {
        "name": "Valve check not performed",
        "valve_checked": False,
        "days": None,
        "order": None,
        "expected": "valve-check"
    },
    {
        "name": "Valve checked, delivery date unknown",
        "valve_checked": True,
        "days": None,
        "order": None,
        "expected": "ask-details"
    },
    {
        "name": "Still leaking within 30 days",
        "valve_checked": True,
        "days": 10,
        "order": "12345",
        "expected": "new-board"
    },
    {
        "name": "Still leaking after 30 days",
        "valve_checked": True,
        "days": 45,
        "order": "12345",
        "expected": "patch-kit"
    },
    {
        "name": "Replacement needed but no order number",
        "valve_checked": True,
        "days": 10,
        "order": None,
        "expected": "ask-details"
    }
]

for case in test_cases:

    issue = Issue(
        product="paddle-board",
        problem="slow-leak",
        valve_checked=case["valve_checked"],
        days_since_delivery=case["days"],
        order_number=case["order"]
    )

    actual = resolve_issue(issue)
    expected = case["expected"]

    print(f"\nTest: {case['name']}")
    print(f"Expected: {expected}")
    print(f"Actual: {actual}")
    print("PASS" if actual == expected else "FAIL")

# %% Test classifier

from app.ai.classifier import classify

question = "My board loses air overnight. Help me."

classification = classify(question)

print(classification.model_dump_json(indent=2))
# %%
# %% Check knowledge base

from app import db

entries = db.get_section("paddle-boards")

print("Number of entries:", len(entries))

for entry in entries:
    print(entry["title"])
    print(entry["content"])
    print("-" * 50)
# %%


# %% Test support agent

import logging
from app.ai.agent import write_reply

logging.basicConfig(
    level=logging.INFO,
    force=True
)

question = "My board loses air overnight. Help me."

answer = write_reply(
    question,
    section="paddle-boards"
)

print(answer.model_dump_json(indent=2))

# %%
# %% Check business rules

from app.ai.rules import resolve_issue

if answer.issue:
    print("Next step:", resolve_issue(answer.issue))
else:
    print("No issue extracted")
# %%

# %% Complete pipeline

from app.ai.decide import decide

question = "My board loses air overnight. Help me."

decision = decide(question)

print(decision.model_dump_json(indent=2))
# %%


# %% Test classifier

from app.ai.classifier import classify

question = "Panel 4 of my HP-S3 is cracked. Order 112-4839201-5528341."

classification = classify(question)

print(classification.model_dump_json(indent=2))

# %% Check shelving knowledge base

from app import db

entries = db.get_section("shelving")

print("Number of entries:", len(entries))

for entry in entries:
    print("\nTITLE:", entry["title"])
    print(entry["content"])
    print("-" * 50)


# %% Test damaged panel business rules

from app.ai.schemas import Issue
from app.ai.rules import resolve_issue

issue = Issue(
    product="shelving",
    problem="damaged-panels",
    order_number="112-4839201-5528341",
    part_numbers=["HP-S3-04"]
)

print("Issue:")
print(issue.model_dump_json(indent=2))

step = resolve_issue(issue)

print("\nNext step:", step)

assert step == "ship-panels"

print("TEST PASSED")

# %%

# %% Test support agent

import logging
from app.ai.agent import write_reply

logging.basicConfig(
    level=logging.INFO,
    force=True
)

question = (
    "Panel 4 of my HP-S3 is cracked. "
    "Order 112-4839201-5528341."
)

answer = write_reply(
    question,
    section="shelving"
)

print(answer.model_dump_json(indent=2))

# %%
# %% Check the extracted issue

from app.ai.rules import resolve_issue

print("Order number:", answer.issue.order_number)
print("Part numbers:", answer.issue.part_numbers)
print("Next step:", resolve_issue(answer.issue))

# %% Isolate the order number extraction problem

corrected_issue = answer.issue.model_copy(
    update={
        "order_number": "112-4839201-5528341"
    }
)

print(corrected_issue.model_dump_json(indent=2))

print("Next step:", resolve_issue(corrected_issue))
# %%

# %% Check exact input

print(repr(question))

# %%
assert "112-4839201-5528341" in question
# %%
# %% Retest agent after extraction improvements

from app.ai.agent import write_reply

question = (
    "Panel 4 of my HP-S3 is cracked. "
    "Order 112-4839201-5528341."
)

answer = write_reply(
    question,
    section="shelving"
)

print(answer.model_dump_json(indent=2))

# %%
assert answer.issue is not None

assert answer.issue.order_number == "112-4839201-5528341"

assert answer.issue.part_numbers == ["HP-S3-04"]

assert answer.issue.problem == "damaged-panels"

print("EXTRACTION TEST PASSED")
# %%

# %% Verify replacement action

from app.ai.rules import resolve_issue

next_step = resolve_issue(answer.issue)

print("Next step:", next_step)

assert next_step == "ship-panels"

print("BUSINESS RULES TEST PASSED")
# %%
# %% Test complete pipeline

from app.ai.decide import decide

question = (
    "Panel 4 of my HP-S3 is cracked. "
    "Order 112-4839201-5528341."
)

decision = decide(question)

print(decision.model_dump_json(indent=2))
# %%


# %% Inspect actual knowledge base policies

from app import db

sections = [
    "shelving",
    "returns-and-warranty",
    "escalation-rules",
    "brand-and-tone"
]

for section in sections:

    print("\n" + "=" * 60)
    print("SECTION:", section)
    print("=" * 60)

    entries = db.get_section(section)

    for entry in entries:

        print("\nTITLE:", entry["title"])
        print(entry["content"])

# %%
# %% Find relevant photo policies

keywords = [
    "photo",
    "picture",
    "image",
    "attachment"
]

for section in sections:

    for entry in db.get_section(section):

        content = entry["content"]

        for line in content.splitlines():

            if any(
                word in line.lower()
                for word in keywords
            ):
                print(section, ":", line)
# %%

# %% Test damaged panel support agent

from app.ai.agent import write_reply

question = (
    "Panel 4 of my HP-S3 is cracked. "
    "Order 112-4839201-5528341."
)

answer = write_reply(
    question,
    section="shelving"
)

print(answer.model_dump_json(indent=2))

# %%
from app import db

for entry in db.get_section("shelving"):
    print(entry["content"])