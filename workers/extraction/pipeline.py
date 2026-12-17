"""Worker-only PDF and speech extraction."""

import asyncio
from collections.abc import Iterator
from functools import partial
from pathlib import Path

from sqlalchemy import select

from studyhub_core.config import get_settings
from studyhub_core.models import DocumentFile, MaterialPassage
from studyhub_core.statuses import ProcessingStage
from workers.extraction.asr import UnreadableRecording
from workers.extraction.audio_reader import iter_audio_passages
from workers.extraction.pdf_reader import iter_page_text
from workers.file_queue import Job, Sessions, fail, publish_passages
from workers.runtime import run_once


def split_passage(item: MaterialPassage, *, overlap: int) -> Iterator[MaterialPassage]:
    text = " ".join(item["text"].replace("\x00", "").split())
    length = get_settings().passage_length
    start = 0
    while start < len(text):
        end = start + length
        if end < len(text) and overlap:
            space = text.rfind(" ", max(start + overlap + 1, end - overlap), end)
            if space != -1:
                end = space
        yield {**item, "text": text[start:end].strip()}
        if end >= len(text):
            break
        start = end - overlap
        space = text.find(" ", start, end)
        if space != -1:
            start = space + 1


def index_pdf(path: Path) -> list[MaterialPassage]:
    overlap = get_settings().passage_overlap
    return [
        item
        for page, text in iter_page_text(path)
        for item in split_passage({"page": page, "text": text}, overlap=overlap)
    ]


def index_material(path: Path) -> list[MaterialPassage]:
    if path.suffix.lower() == ".pdf":
        return index_pdf(path)
    return [
        item
        for passage in iter_audio_passages(path, get_settings().passage_length)
        for item in split_passage(passage, overlap=0)
    ]


async def extract_file(sessions: Sessions, job: Job, storage: Path) -> None:
    async with sessions() as db:
        key = await db.scalar(select(DocumentFile.storage_key).where(job.owned()))
    if key is None:
        return
    try:
        passages = await asyncio.to_thread(index_material, storage / key)
    except UnreadableRecording as error:
        await fail(sessions, job, str(error))
        return
    if not passages:
        await fail(sessions, job, "Файл не содержит распознанного текста или речи.")
        return
    await publish_passages(sessions, job, passages)


async def run_extraction(sessions: Sessions, storage: Path | None = None) -> bool:
    handler = partial(extract_file, storage=storage or get_settings().storage_path)
    return await run_once(sessions, ProcessingStage.EXTRACTION, handler)
