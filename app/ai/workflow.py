import asyncio
import logging

from time import monotonic

from app.config import settings

from app.ai.decide import decide

from app.ai.quota_controller import QuotaDeferred


logger = logging.getLogger(__name__)


async def decide_with_deadline(
    thread_text: str,
    has_attachments: bool,
):

    started = monotonic()

    deadline = settings.ai_workflow_timeout_seconds

    timeout = asyncio.timeout(deadline)

    try:

        async with timeout:

            decision = await decide(
                thread_text,
                has_attachments,
            )

        logger.info(
            "ai_workflow_completed latency_seconds=%.3f",
            monotonic() - started,
        )

        return decision

    except TimeoutError as error:

        if not timeout.expired():
            raise

        logger.warning(
            "ai_workflow_timeout latency_seconds=%.3f",
            monotonic() - started,
        )

        raise QuotaDeferred(
            model_id="workflow",
            reason="workflow-timeout",
            retry_after=None,
        ) from error