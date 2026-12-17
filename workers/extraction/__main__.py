import asyncio

from workers.extraction.pipeline import run_extraction
from workers.runtime import run_worker

if __name__ == "__main__":
    asyncio.run(run_worker(run_extraction))
