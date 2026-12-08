
import json
import math

from pydantic_core import to_jsonable_python

from pydantic_ai import ModelRequestContext


class TokenEstimationError(RuntimeError):
    """Input token reservation could not be calculated."""


def estimate_input_tokens(
    request_context: ModelRequestContext,
    safety_multiplier: float = 1.25,
    overhead_tokens: int = 512,
) -> int:
    """Estimate a conservative token reservation for text requests.

    This is a local estimate, not an exact Gemini tokenizer.
    """

    if safety_multiplier < 1:
        raise ValueError(
            "safety_multiplier must be at least 1"
        )

    if overhead_tokens < 0:
        raise ValueError(
            "overhead_tokens cannot be negative"
        )

    try:

        payload = {
            "messages": to_jsonable_python(
                request_context.messages
            ),
            "request_parameters": to_jsonable_python(
                request_context.model_request_parameters
            ),
        }

        serialized = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        )

    except (
        TypeError,
        ValueError,
    ) as error:

        raise TokenEstimationError(
            "Unable to estimate model input tokens"
        ) from error

    byte_count = len(
        serialized.encode("utf-8")
    )

    # Deliberately conservative for text workloads.
    # Do not interpret this as an exact token count.
    estimated_tokens = math.ceil(
        byte_count * safety_multiplier
    )

    return max(
        1,
        estimated_tokens + overhead_tokens,
    )
