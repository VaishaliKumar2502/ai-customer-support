
# %% Setup

import sys
import logging
from pathlib import Path

import nest_asyncio


current = (
    Path(__file__).resolve().parent
    if "__file__" in globals()
    else Path.cwd()
)

for folder in [current, *current.parents]:

    if (
        (folder / "app").is_dir()
        and (folder / "pyproject.toml").exists()
    ):

        project_root = folder
        break

else:

    raise RuntimeError(
        "Could not find project root"
    )


if str(project_root) not in sys.path:

    sys.path.insert(
        0,
        str(project_root),
    )


nest_asyncio.apply()


logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s %(levelname)s "
        "%(name)s: %(message)s"
    ),
    force=True,
)


from app.config import settings
from app.ai.decide import decide


print("Primary classifier:", settings.classifier_model)
print("Primary agent:", settings.agent_model)

print(
    "Classifier fallback:",
    settings.classifier_fallback_model,
)

print(
    "Agent fallback:",
    settings.agent_fallback_model,
)

print(
    "Fallback enabled:",
    settings.ai_fallback_enabled,
)


# %% Test paddle-board troubleshooting

question = "My board loses air overnight."

decision = decide(question)

print(decision.model_dump_json(indent=2))

assert decision.action == "reply"

print("PASS: Paddle-board troubleshooting")


# %% Test damaged shelving replacement

question = (
    "Panel 4 of my HP-S3 is cracked. "
    "Order 112-4839201-5528341."
)

decision = decide(question)

print(decision.model_dump_json(indent=2))

assert decision.action == "escalate"

assert decision.proposed_action == "ship-panels"

print("PASS: Damaged shelving replacement")


# %% Test mandatory refund escalation

question = "I want a refund for my order."

decision = decide(question)

print(decision.model_dump_json(indent=2))

assert decision.action == "escalate"

assert decision.proposed_action is None

assert not decision.reason.startswith(
    "Technical AI failure:"
)

print("PASS: Refund escalation")


# %% Test specific order tracking

question = "Where is my order 12345?"

decision = decide(question)

print(decision.model_dump_json(indent=2))

assert decision.action == "escalate"

assert not decision.reason.startswith(
    "Technical AI failure:"
)

print("PASS: Order tracking escalation")
