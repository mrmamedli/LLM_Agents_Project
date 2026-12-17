FROM python:3.12-slim-bookworm AS dependencies

ENV POETRY_VERSION=2.1.1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_NO_INTERACTION=1

WORKDIR /app
RUN pip install --no-cache-dir "poetry==$POETRY_VERSION"
COPY pyproject.toml poetry.lock ./
RUN poetry install --only main --no-root

FROM dependencies AS migration-deps
RUN poetry install --only migrations --no-root

FROM dependencies AS extraction-deps
RUN poetry install --only extraction --no-root

FROM dependencies AS llm-deps
RUN poetry install --only llm --no-root

FROM llm-deps AS api-deps
RUN poetry install --only api,migrations --no-root

FROM python:3.12-slim-bookworm AS base
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY studyhub_core ./studyhub_core

FROM base AS migrations
COPY --from=migration-deps /app/.venv /app/.venv
COPY alembic.ini ./
COPY alembic ./alembic
CMD ["alembic", "upgrade", "head"]

FROM base AS worker
COPY workers/__init__.py workers/runtime.py workers/file_queue.py ./workers/

FROM worker AS embedding
COPY --from=dependencies /app/.venv /app/.venv
COPY workers/embedding.py ./workers/
CMD ["python", "-m", "workers.embedding"]

FROM worker AS analysis
COPY --from=llm-deps /app/.venv /app/.venv
COPY workers/analysis.py ./workers/
CMD ["python", "-m", "workers.analysis"]

FROM worker AS extraction
ENV TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata \
    HF_HOME=/app/data/models
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr-eng tesseract-ocr-rus \
    && rm -rf /var/lib/apt/lists/*
COPY --from=extraction-deps /app/.venv /app/.venv
COPY workers/extraction ./workers/extraction
CMD ["python", "-m", "workers.extraction"]

FROM base AS api
COPY --from=api-deps /app/.venv /app/.venv
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY studyhub_mcp ./studyhub_mcp
RUN mkdir -p /app/data/uploads
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
