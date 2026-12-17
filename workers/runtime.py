"""Run one file at a time per process. Scale with additional replicas."""

import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable

from studyhub_core.config import get_settings
from studyhub_core.db import SessionLocal, engine
from studyhub_core.statuses import ProcessingStage
from workers.file_queue import Job, Sessions, claim, fail, renew

logger = logging.getLogger(__name__)
Handler = Callable[[Sessions, Job], Awaitable[None]]


async def heartbeat(sessions: Sessions, job: Job) -> None:
    interval = get_settings().worker_lease_seconds / 3
    while True:
        await asyncio.sleep(interval)
        if not await renew(sessions, job):
            logger.info("Lease ended for %s", job)
            return


async def run_once(sessions: Sessions, stage: ProcessingStage, handler: Handler) -> bool:
    job = await claim(sessions, stage)
    if job is None:
        return False

    logger.info("Processing %s", job)
    async with asyncio.TaskGroup() as group:
        pulse = group.create_task(heartbeat(sessions, job))
        try:
            await handler(sessions, job)
        except Exception:
            logger.exception("Could not process %s", job)
            await fail(
                sessions, job, "Ошибка обработки файла. Попробуйте запустить обработку повторно."
            )
        finally:
            pulse.cancel()
    return True


async def run_worker(process_next: Callable[[Sessions], Awaitable[bool]]) -> None:
    logging.basicConfig(level=logging.INFO)
    poll_seconds = get_settings().worker_poll_seconds
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    logger.info("Waiting for jobs")
    try:
        while not stop.is_set():
            if not await process_next(SessionLocal):
                await asyncio.sleep(poll_seconds)
    finally:
        await engine.dispose()
