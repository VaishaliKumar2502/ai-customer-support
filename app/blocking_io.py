"""Serialize blocking email I/O off the event loop; drain on cancellation."""

import asyncio
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from contextvars import copy_context
from functools import partial

logger = logging.getLogger(__name__)
# One process still handles one email at a time. Keep httplib2 construction,
# requests and cleanup on the same OS thread, not the default thread pool.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="email-io")


async def run_blocking(function, /, *args, **kwargs):
    """Do not abandon a running call or start new work after cancellation."""
    loop = asyncio.get_running_loop()
    call = partial(function, *args, **kwargs)
    future = loop.run_in_executor(_executor, copy_context().run, call)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # Cancellation of an await cannot stop a running native thread.
        # Keep ownership of the future until it settles, even on repeated cancel.
        while not future.done():
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                continue
            except Exception:  # noqa: BLE001 - consume the completed I/O failure below
                break
        if not future.cancelled():
            error = future.exception()
            if error is not None:
                logger.warning(
                    "cancelled_io_failed error_type=%s", type(error).__name__
                )
        raise


@asynccontextmanager
async def blocking_resource(factory):
    """Close even if cancellation occurs while the resource is being opened."""
    resources = []

    def create():
        resource = factory()
        resources.append(resource)
        return resource

    try:
        yield await run_blocking(create)
    finally:
        if resources:
            active_error = sys.exception()
            try:
                await run_blocking(resources[0].close)
            except Exception as error:  # noqa: BLE001 - preserve the original failure
                if active_error is None:
                    raise
                logger.warning("io_close_failed error_type=%s", type(error).__name__)
