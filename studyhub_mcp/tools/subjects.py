from pydantic import TypeAdapter

from app.schemas import SubjectCreate, SubjectOut
from studyhub_mcp.client import request


async def list_subjects() -> list[SubjectOut]:
    """List the current user's subjects and their IDs."""
    response = await request("GET", "subjects")
    return TypeAdapter(list[SubjectOut]).validate_json(response.content)


async def create_subject(name: str) -> SubjectOut:
    """Create a new subject for the current user."""
    response = await request("POST", "subjects", payload=SubjectCreate(name=name))
    return SubjectOut.model_validate_json(response.content)
