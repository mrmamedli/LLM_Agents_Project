# LLM_Agents_Project
StudyHub manages study PDFs and audio recordings, answers questions about course materials, tracks
deadlines and exports an iCalendar feed. The HTTP contract is defined in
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

Start PostgreSQL, run migrations, and start the API during backend development:

```bash
docker compose up -d database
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
`APP_PORT` in `.env` to publish the frontend on a different port.

### Questions about study materials

1. Upload a PDF (up to 50 MiB) or an MP3, WAV, M4A, MP4 or WebM recording
   (up to 1 GiB). PyMuPDF and Tesseract (`rus+eng`) read PDF pages.
   For recordings PyAV decodes the first audio track in bounded windows,
   and Faster Whisper `small` transcribes it locally on CPU in INT8.
2. StudyHub indexes passages in PostgreSQL with their original page numbers
   or recording timestamps. It keeps uploaded originals in the uploads volume
   so timestamp links can open the same video or audio. A video without an
   audio track receives a processing error with an explanation. Background
   analysis reuses passages to build the summary and extract deadlines in
   bounded batches. The question endpoint can build a missing index on demand.
3. In **Вопросы по материалам**, BM25 ranks passages within the selected
   subject and sends up to six to the chat model. Sources link directly to the
   matching page or recording time. A question with insufficient evidence
   returns `answer: null`.

The authenticated API is `POST /api/subjects/{id}/questions` with a JSON body
such as `{"question":"Что такое градиентный спуск?"}`. The response fields are
`answer`, `sources` and `unreadable_files`. Migration `20261021_0004` clears
derived passage caches so older PDFs can be indexed with OCR on their next use.

Docker installs the OCR language packs. For a backend running on the host,
install the English and Russian Tesseract language data and set
`TESSDATA_PREFIX` to the directory containing the trained data if needed.
Faster Whisper downloads its weights on first audio use. Compose stores them
in the `model_cache` volume. Leave `ASR_LANGUAGE` empty for automatic language
detection, or set it to `ru` for explicitly Russian recordings.

#### Transcription adapters and ADR-001 evaluation

`SpeechRecognizer` exposes one operation, `transcribe(path)`, and yields ordered
`SpeechSegment(text, start_ms, end_ms)` records with timestamps relative to
playback. `get_speech_recognizer()` selects the local Faster Whisper adapter.
An external adapter can implement this contract and handle upload, polling and
response conversion inside its own implementation. The RAG index consumes the
same normalized segments from either adapter.

After `poetry install` and the initial model download, use a recording and its
manually verified UTF-8 transcript:

```bash
poetry run python -m app.services.asr_benchmark lecture.mp4 reference.txt --language ru
```

The benchmark reports WER (word error rate) and RTF (processing seconds divided
by recording seconds). WER ignores punctuation, capitalization and the
difference between е and ё. RTF includes decoding, inference and local
model initialization. Cache the weights before timing and record hardware,
model, threads and file format when comparing runs. Use typical Russian lecture
recordings, including a 90-minute sample, for acceptance measurements.

Docker Compose uses the local Ollama service by default. For a backend running
directly on the host, start Ollama with `docker compose up -d ollama` alongside
the database. To use another OpenAI-compatible provider, set `OPENAI_API_KEY`,
`MODEL_NAME` and `DOCKER_OPENAI_BASE_URL` for Compose or `OPENAI_BASE_URL` for
local development. That provider receives the question and retrieved passages for RAG, and
extracted text in batches for summaries and deadlines.

### Email behavior

`EMAILS_ENABLED=false` is the default Compose debugging mode. Verification
emails are not sent and newly registered accounts are immediately verified, so
the frontend logs in directly after registration.

For a real deployment, configure SMTP and enable email delivery:

```dotenv
EMAILS_ENABLED=true
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=studyhub
SMTP_PASSWORD=replace-me
SMTP_FROM_EMAIL=noreply@example.com
SMTP_START_TLS=true
SMTP_USE_TLS=false
COOKIE_SECURE=true
```

`SMTP_START_TLS` and `SMTP_USE_TLS` cannot both be enabled. Set
`COOKIE_SECURE=true` only when StudyHub is served through HTTPS.

Stop the stack while preserving data with `docker compose down`. To also delete
uploaded files and database data, run `docker compose down --volumes`.

## Migrations

After changing SQLAlchemy models, create and review a migration:

```bash
poetry run alembic revision --autogenerate -m "describe change"
poetry run alembic upgrade head
```
