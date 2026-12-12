import asyncio
import logging
import signal

from app import db
from app.ai.quota_controller import shared_quota_controller
from app.blocking_io import blocking_resource, run_blocking
from app.config import settings
from app.gmail import Gmail
from app.pipeline import (
    MAX_ATTEMPTS,
    handle_message,
)
from app.reconciliation import reconcile_deliveries_async
from app.release_policy import require_autonomous_delivery

logging.basicConfig(
    level=logging.INFO,
    format=("%(asctime)s %(levelname)s %(name)s %(message)s"),
)

logger = logging.getLogger("poller")


async def poll_once() -> int:

    recovered = await run_blocking(
        db.recover_expired_events,
        max_attempts=MAX_ATTEMPTS,
        limit=settings.worker_recovery_batch_size,
    )

    if recovered:
        logger.warning(
            "abandoned_events_recovered count=%d",
            recovered,
        )

    async with blocking_resource(Gmail) as gmail:
        await reconcile_deliveries_async(gmail)
        deferred_ids = await run_blocking(db.list_due_deferred_message_ids)

        failed_ids = await run_blocking(
            db.list_retryable_failed_message_ids,
            max_attempts=MAX_ATTEMPTS,
        )

        new_ids = await run_blocking(gmail.list_new_message_ids)

        message_ids = list(
            dict.fromkeys(
                [
                    *deferred_ids,
                    *failed_ids,
                    *new_ids,
                ]
            )
        )

        logger.info(
            "poll_discovered new=%d deferred=%d failed=%d unique=%d",
            len(new_ids),
            len(deferred_ids),
            len(failed_ids),
            len(message_ids),
        )

        for message_id in message_ids:
            try:
                await handle_message(
                    gmail,
                    message_id,
                )
            # Isolate individual email failures so other messages
            # can continue processing.
            except Exception as error:  # noqa: BLE001
                logger.error(
                    "email_processing_failed error_type=%s",
                    type(error).__name__,
                )

        return len(message_ids)


async def main() -> None:

    from time import monotonic

    logger.info(
        "Polling every %s seconds",
        settings.poll_interval_seconds,
    )

    next_cleanup_at = 0.0

    while True:
        try:
            if (
                settings.ai_quota_backend == "postgres"
                and monotonic() >= next_cleanup_at
            ):
                try:
                    deleted = (
                        await shared_quota_controller.store.cleanup_expired_attempts()
                    )

                    logger.info(
                        "quota_cleanup deleted=%d",
                        deleted,
                    )

                    next_cleanup_at = monotonic() + 86400

                # Quota maintenance failures must not terminate
                # the main polling service.
                except Exception as error:  # noqa: BLE001
                    logger.error(
                        "quota_cleanup_failed error_type=%s",
                        type(error).__name__,
                    )

                    # Retry maintenance later,
                    # rather than every polling cycle.

                    next_cleanup_at = monotonic() + 3600

            count = await poll_once()

            if count:
                logger.info(
                    "Poll examined %s messages",
                    count,
                )

        # Contain unexpected failures at the outer polling
        # boundary to preserve service availability.
        except Exception as error:  # noqa: BLE001
            logger.error(
                "poll_failed error_type=%s",
                type(error).__name__,
            )

        await asyncio.sleep(settings.poll_interval_seconds)


async def run_worker() -> None:
    """Handle SIGTERM gracefully on the macOS/Linux deployment target."""
    require_autonomous_delivery()
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    if task is None:
        raise RuntimeError("Worker must run in an asyncio task")
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        await main()
    except asyncio.CancelledError:
        logger.info("poller_shutdown_complete")
        raise
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


if __name__ == "__main__":
    try:
        asyncio.run(run_worker())
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
