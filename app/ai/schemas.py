from typing import Literal

from pydantic import BaseModel, Field, field_validator

Section = Literal[
    "paddle-boards", "shelving", "returns-and-warranty", "shipping", "other"
]


class Classification(BaseModel):
    section: Section
    language: str = Field(
        description="Language of the latest customer message, e.g. English"
    )
    needs_human: bool = Field(description="True when an always-escalate rule applies")
    reason: str = Field(description="One sentence explaining the classification")
    acknowledgement: str = Field(
        description="Short note to the customer, in their language, that a colleague replies"
    )


class Issue(BaseModel):
    product: Literal["paddle-board", "shelving"]
    problem: Literal[
        "missing-accessory",
        "slow-leak",
        "seam-split",
        "missing-hardware",
        "damaged-panels",
        "damaged-frame",
        "wrong-finish",
    ]
    order_number: str | None = Field(
        default=None,
        description=(
            "The order number explicitly provided by the "
            "customer anywhere in the email thread. "
            "Copy it exactly, including hyphens. "
            "Set to null only when no order number is provided. "
            "Never invent an order number."
        ),
    )
    days_since_delivery: int | None = Field(default=None, ge=0, strict=True)
    valve_checked: bool = Field(
        default=False, description="True when the valve check was done"
    )
    part_numbers: list[str] = Field(
        default_factory=list,
        description="Part numbers of damaged panels, e.g. HP-S3-04",
    )

    @field_validator("order_number")
    @classmethod
    def normalize_order_number(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @field_validator("part_numbers")
    @classmethod
    def normalize_part_numbers(cls, values: list[str]) -> list[str]:
        return list(
            dict.fromkeys(value.strip().upper() for value in values if value.strip())
        )


class AgentReply(BaseModel):
    action: Literal["reply", "escalate"]
    reply: str = Field(description="The email to the customer, plain text")
    reasoning: str = Field(description="Which knowledge base entries you used, and why")
    enough_information: bool = Field(
        description="True when the knowledge base answers the question"
    )
    promises_an_action: bool = Field(
        description="True when the reply promises a refund, shipment, replacement, date, or call"
    )
    issue: Issue | None = Field(
        default=None,
        description="Fill in when the customer reports a problem with a product",
    )


class Decision(BaseModel):
    action: Literal["reply", "escalate"]
    section: str
    reply: str
    reason: str
    proposed_action: str | None = None
    reason_code: str | None = None
    failure_kind: (
        Literal["isolated_plan_validation", "isolated_composition_validation"] | None
    ) = None
    validation_code: str | None = None
    classified_language: str | None = None
    selected_language: str | None = None
