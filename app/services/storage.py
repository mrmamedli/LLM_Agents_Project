import uuid
from collections.abc import Sequence
from pathlib import Path

from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool

from studyhub_core.config import Settings

CHUNK_SIZE = 1024 * 1024
MEDIA_TYPES = {
    ".pdf": ("application/pdf",),
    ".mp3": ("audio/mpeg", "audio/mp3"),
    ".wav": ("audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"),
    ".m4a": ("audio/mp4", "audio/x-m4a", "audio/m4a", "video/mp4"),
    ".mp4": ("video/mp4", "application/mp4"),
    ".webm": ("video/webm",),
}


class UploadTooLarge(ValueError):
    pass


async def save_upload(upload: UploadFile, settings: Settings) -> str:
    root = settings.storage_path
    root.mkdir(parents=True, exist_ok=True)
    suffix = Path(upload.filename or "").suffix.lower()
    key = f"{uuid.uuid4()}{suffix}"
    target = root / key
    max_mib = settings.max_pdf_mib if suffix == ".pdf" else settings.max_recording_mib
    size = 0
    try:
        with target.open("wb") as destination:
            while chunk := await upload.read(CHUNK_SIZE):
                size += len(chunk)
                if size > max_mib * CHUNK_SIZE:
                    raise UploadTooLarge(f"File exceeds {max_mib} MiB")
                await run_in_threadpool(destination.write, chunk)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()
    return key


def delete_file(root: Path, key: str) -> None:
    (root / key).unlink(missing_ok=True)


def delete_files(root: Path, keys: Sequence[str]) -> None:
    failures = []
    for key in keys:
        try:
            delete_file(root, key)
        except OSError as error:
            failures.append(error)
    if failures:
        raise ExceptionGroup("Failed to remove uploaded files", failures)
