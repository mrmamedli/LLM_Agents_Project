# LLM_Agents_Project
StudyHub processes study PDFs, audio and video, answers questions about course
materials, tracks deadlines and exports an iCalendar feed. The HTTP contract is defined in
[`openapi.yaml`](openapi.yaml).

## Stack

- Python 3.12, FastAPI, Pydantic v2
- PostgreSQL 17 with pgvector, asyncpg, and asynchronous SQLAlchemy 2.x sessions
- Hybrid retrieval with bm25s, BGE-M3 and reciprocal rank fusion
- Nginx frontend with same-origin proxying to the FastAPI backend
- Alembic migrations
- Poetry dependency management
- Ruff linting/formatting and Mypy strict type checking
- Pytest API and service tests

## Codex and MCP

The [StudyHub plugin](plugins/studyhub/) bundles the MCP connection and four
skills for homework review, exam practice, lecture analysis and study planning.
With StudyHub running locally on port 8080 in single-user mode, install from
the repository root and start a new Codex chat.

```bash
codex plugin marketplace add .
codex plugin add studyhub@studyhub-local
```

Try `$studyhub:study-planner` to plan the week from your deadlines.
See the [plugin guide](docs/deployment.md#плагин-studyhub-для-codex) for all four skills.

The [studyhub_mcp](studyhub_mcp/) package serves Streamable HTTP at `/mcp` in the API process. Authentication is
enabled by default. For local single-user use, set `LOCAL_NO_AUTH=true` and
keep `APP_HOST=127.0.0.1`. The UI and MCP will share an isolated local profile.
For a personal account, create a token under **API-токены** in the StudyHub UI.
Set `STUDYHUB_API_TOKEN` in the Codex process environment, then configure the
server with your deployment URL and restart Codex.

```bash
codex mcp add studyhub --url https://studyhub.example.com/mcp --bearer-token-env-var STUDYHUB_API_TOKEN
```

See [Codex setup, tools and authentication](docs/deployment.md#studyhub-mcp).

## Processes

The API (`app/`) and MCP (`studyhub_mcp/`) run together. The three
[workers](workers/) run independently. They exchange jobs and results through
PostgreSQL and share [configuration, models and the embedding client](studyhub_core/).
Only the extraction worker needs access to uploaded files and the OCR and speech libraries.

## Local development

Install Poetry, then install all dependencies:

```bash
poetry install
cp .env.example .env
```

Point the `DB_*` variables in `.env` at PostgreSQL with pgvector installed.
The migration enables the `vector` extension. If the application role lacks
permission, have the database owner enable it before running Alembic.

```bash
poetry run alembic upgrade head
poetry run uvicorn app.main:app --reload
```

Run `make ollama` to prepare both models (requires Docker Compose for configuration),
or start Ollama and pull `qwen2.5:latest` and `bge-m3` manually.
Start the three workers in separate terminals. All processes use the same database.
The API and the extraction worker share `STORAGE_PATH`.

```bash
poetry run python -m workers.extraction
poetry run python -m workers.analysis
poetry run python -m workers.embedding
```

The API is available at <http://localhost:8000>, Swagger UI at
<http://localhost:8000/docs>, and ReDoc at <http://localhost:8000/redoc>.

Run quality checks:

```bash
poetry run ruff format --check .
poetry run ruff check .
poetry run mypy app studyhub_core studyhub_mcp workers tests
make pytest
```

Apply formatting with `poetry run ruff format .`.

Run tests only through `make pytest`. The Make target uses
[`.env.test`](.env.test) and Docker Compose to start a temporary PostgreSQL 17
instance with pgvector. It runs migrations, checks the schema with Alembic,
runs the tests and removes the container on exit. Each database test gets
its own schema. Direct pytest invocation exits with a usage message.

To run a subset, use `make pytest TEST_SRC=tests/test_worker.py`.

## Docker with native Ollama on macOS

Install Ollama on the Mac to use Metal. Start Docker (OrbStack or Docker
Desktop) and run the following from the repository root with Python 3 installed:

```bash
brew install ollama
cp -n .env.example .env
make up
```

Use `make workers` to start native Ollama, PostgreSQL, migrations and the three
workers. To include the API, use `make up` for the full stack or run
`docker compose up --wait --build backend` alongside the workers.
Both Make targets reuse a
running Ollama on localhost:11434 or start it in the background (log in
`data/ollama.log`). They download missing models (`bge-m3` and
`qwen2.5:latest` by default) before starting containers.

If upgrading, stop the old Ollama container first and change
`DOCKER_OPENAI_BASE_URL` in your existing `.env` to
`http://host.docker.internal:11434/v1`. The old model volume is preserved.

Use `make stop-ollama` to stop only the native server or `make down` to stop
the Compose stack first and then Ollama. Both commands also stop a server you
started manually on 127.0.0.1:11434. To keep Ollama available to other apps,
run `docker compose down` instead. All three commands preserve data volumes.

Open StudyHub at <http://localhost:8080>. Swagger UI is available at
<http://localhost:8080/docs>, ReDoc at <http://localhost:8080/redoc>, and the
backend health endpoint at <http://localhost:8080/health>.

Set `PROCESSING_WORKER_REPLICAS` and `LLM_WORKER_REPLICAS` in `.env`
(default 1 each) or run
`docker compose up -d --build --scale processing-worker=3 --scale llm-worker=1`.

Compose runs six long-lived services and one migration job.

- `database` runs PostgreSQL 17 with pgvector.
- `migrate` runs Alembic once the database is healthy. The API and workers wait for it to succeed.
- `backend` runs FastAPI and MCP under Uvicorn.
- `frontend` serves the static application through Nginx and proxies requests to the backend.
- `processing-worker` extracts text from PDFs and recordings.
- `llm-worker` reads stored passages and generates notes and deadlines.
- `embedding-worker` computes vectors for existing and newly extracted passages.

Uploaded files and database data are stored in the `uploads` and `postgres_data`
named volumes. The backend and database are not published to the host. Change
`APP_PORT` in `.env` to publish the frontend on a different port. For a
deployment configuration, see [Deployment](docs/deployment.md).

## Documentation

- [Architecture and material processing](docs/architecture.md)
  - [Container diagram — REST API and MCP](docs/architecture.md#диаграмма-контейнеров)
  - [File processing — from upload to summary](docs/architecture.md#от-загрузки-до-конспекта)
  - [Question answering — retrieval and citations](docs/architecture.md#ответы-по-материалам)
- [Deployment and configuration](docs/deployment.md)
- [Evaluation and benchmark commands](docs/evaluation.md)
- [ADR-001 — video transcription](docs/adr/001-transcription.md)
- [ADR-002 — PostgreSQL file queue and workers](docs/adr/002-postgres-file-worker.md)
- [ADR-003 — hybrid retrieval for material Q&A](docs/adr/003-hybrid-rag.md)
- [ADR-004 — HTTP MCP server in FastAPI](docs/adr/004-http-mcp.md)

## Migrations

After changing SQLAlchemy models, create and review a migration:

```bash
poetry run alembic revision --autogenerate -m "describe change"
poetry run alembic upgrade head
```
