# LLM_Agents_Project
StudyHub processes study PDFs, audio and video, answers questions about course
materials, tracks deadlines and exports an iCalendar feed. The HTTP contract is defined in
[`openapi.yaml`](openapi.yaml).

## Stack

- Python 3.12, FastAPI, Pydantic v2
- PostgreSQL 17, asyncpg, and asynchronous SQLAlchemy 2.x sessions
- Nginx frontend with same-origin proxying to the FastAPI backend
- Alembic migrations
- Poetry dependency management
- Ruff linting/formatting and Mypy strict type checking
- Pytest API and service tests

## Local development

Install Poetry, then install all dependencies:

```bash
poetry install
cp .env.example .env
```

Point the `DB_*` variables in `.env` at a PostgreSQL instance reachable from
your host. Then run the migrations and start the API:

```bash
poetry run alembic upgrade head
poetry run uvicorn app.main:app --reload
```

The API is available at <http://localhost:8000>, Swagger UI at
<http://localhost:8000/docs>, and ReDoc at <http://localhost:8000/redoc>.

Run quality checks:

```bash
poetry run ruff format --check .
poetry run ruff check .
poetry run mypy app tests
poetry run pytest
```

Apply formatting with `poetry run ruff format .`.

## Docker

Copy the environment template and start the complete frontend, backend, and
PostgreSQL stack:

```bash
cp .env.example .env
docker compose up --build
```

Open StudyHub at <http://localhost:8080>. Swagger UI is available at
<http://localhost:8080/docs>, ReDoc at <http://localhost:8080/redoc>, and the
backend health endpoint at <http://localhost:8080/health>.

The stack contains four services:

- `frontend` serves the static application through Nginx and proxies `/api`,
  documentation, and health requests to the backend;
- `backend` waits for PostgreSQL, applies all Alembic migrations, and starts
  Uvicorn;
- `database` runs PostgreSQL 17;
- `ollama` serves the local `qwen2.5:latest` chat model.

Uploaded files and database data are stored in the `uploads` and `postgres_data`
named volumes. The backend and database are not published to the host. Change
`APP_PORT` in `.env` to publish the frontend on a different port. For a
deployment configuration, see [Deployment](docs/deployment.md).

## Documentation

- [Architecture and material processing](docs/architecture.md)
- [Deployment and configuration](docs/deployment.md)
- [Evaluation and benchmark commands](docs/evaluation.md)
- [ADR-001 — video transcription](docs/adr/001-transcription.md)

## Migrations

After changing SQLAlchemy models, create and review a migration:

```bash
poetry run alembic revision --autogenerate -m "describe change"
poetry run alembic upgrade head
```
