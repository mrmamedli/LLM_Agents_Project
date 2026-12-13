import uuid
from pathlib import Path

from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool

CHUNK_SIZE = 1024 * 1024
MAX_PDF_MIB = 50
MAX_RECORDING_MIB = 1024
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


async def save_upload(upload: UploadFile, root: Path) -> str:
    root.mkdir(parents=True, exist_ok=True)
    suffix = Path(upload.filename or "").suffix.lower()
    key = f"{uuid.uuid4()}{suffix}"
    target = root / key
    max_mib = MAX_PDF_MIB if suffix == ".pdf" else MAX_RECORDING_MIB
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
