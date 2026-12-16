"""Analyse saved passages using the configured chat model."""

import asyncio

from app.services.file_queue import Sessions
from app.services.processing import analyse_file
from app.statuses import ProcessingStage
from app.worker import run_once, run_worker


async def run_analysis(sessions: Sessions) -> bool:
    return await run_once(sessions, ProcessingStage.ANALYSIS, analyse_file)


if __name__ == "__main__":
    asyncio.run(run_worker(run_analysis))
