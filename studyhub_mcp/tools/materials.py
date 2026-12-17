import base64
from pathlib import Path
from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp.exceptions import ToolError
from pydantic import StringConstraints, TypeAdapter

from app.schemas import FileCard, FileOut
from app.services.storage import MEDIA_TYPES
from studyhub_mcp.client import request


async def list_materials(subject_id: UUID) -> list[FileOut]:
    """List files and processing statuses for a subject."""
    response = await request("GET", f"subjects/{subject_id}/files")
    return TypeAdapter(list[FileOut]).validate_json(response.content)


async def get_material(file_id: UUID) -> FileCard:
    """Get file metadata, summary and deadlines."""
    response = await request("GET", f"files/{file_id}")
    return FileCard.model_validate_json(response.content)


async def upload_material(
    subject_id: UUID,
    filename: Annotated[str, StringConstraints(max_length=512)],
    content_base64: str,
) -> FileOut:
    """Queue a small PDF or recording from base64 bytes. Max JSON body 4 MiB. No paths or URLs."""
    suffix = Path(filename).suffix.lower()
    if suffix not in MEDIA_TYPES or "/" in filename or "\\" in filename or not content_base64:
        raise ToolError("Expected a PDF or recording filename and nonempty base64 content")
    try:
        data = base64.b64decode(content_base64, validate=True)
    except ValueError as error:
        raise ToolError("Invalid base64 content") from error
    response = await request(
        "POST",
        f"subjects/{subject_id}/files",
        files={"file": (filename, data, MEDIA_TYPES[suffix][0])},
    )
    return FileOut.model_validate_json(response.content)
