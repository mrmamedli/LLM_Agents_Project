"""Extract passages from PDFs and recordings."""

import asyncio
from functools import partial
from pathlib import Path

from app.config import get_settings
from app.services.extraction import extract_file
from app.services.file_queue import Sessions
from app.statuses import ProcessingStage
from app.worker import run_once, run_worker


async def run_extraction(sessions: Sessions, storage: Path | None = None) -> bool:
    handler = partial(extract_file, storage=storage or get_settings().storage_path)
    return await run_once(sessions, ProcessingStage.EXTRACTION, handler)


if __name__ == "__main__":
    asyncio.run(run_worker(run_extraction))
