"""Generate passage and query vectors with the same local Ollama model."""

import math

import httpx
from pydantic import BaseModel

from studyhub_core.config import get_settings
from studyhub_core.models import EMBEDDING_DIM


class EmbeddingUnavailable(Exception):
    """The embedding service is unavailable or returned invalid vectors."""


class EmbeddingResponse(BaseModel):
    embeddings: list[list[float]]


async def embed(texts: list[str], *, timeout: float) -> list[list[float]]:
    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{settings.ollama_url.rstrip('/')}/api/embed",
                json={"model": settings.embedding_model, "input": texts, "truncate": False},
            )
            response.raise_for_status()
        vectors = EmbeddingResponse.model_validate_json(response.content).embeddings
    except (httpx.HTTPError, ValueError) as error:
        raise EmbeddingUnavailable from error
    if len(vectors) != len(texts) or any(
        len(vector) != EMBEDDING_DIM or not 0 < math.hypot(*vector) < math.inf for vector in vectors
    ):
        raise EmbeddingUnavailable
    return vectors
