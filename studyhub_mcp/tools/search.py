from uuid import UUID

from app.schemas import MaterialAnswer, MaterialQuery, MaterialQuestion, SearchResults
from studyhub_mcp.client import request


async def search_materials(subject_id: UUID, query: MaterialQuery) -> SearchResults:
    """Search indexed passages without chat generation. Cite the file and page or timestamp."""
    response = await request(
        "POST", f"subjects/{subject_id}/search", payload=MaterialQuestion(question=query)
    )
    return SearchResults.model_validate_json(response.content)


async def ask_materials(subject_id: UUID, question: MaterialQuery) -> MaterialAnswer:
    """Ask the StudyHub chat model a question. A null answer means insufficient evidence."""
    response = await request(
        "POST", f"subjects/{subject_id}/questions", payload=MaterialQuestion(question=question)
    )
    return MaterialAnswer.model_validate_json(response.content)
