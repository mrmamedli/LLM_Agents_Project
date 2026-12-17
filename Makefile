PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,poetry run python)
TEST_SRC ?= tests

.PHONY: pytest
pytest:
	@set -eu; \
	export STUDYHUB_ENV_FILE="$$PWD/.env.test"; \
	unset DB_HOST DB_PORT DB_USERNAME DB_PASSWORD DB_NAME; \
	project="studyhub-tests-$$$$"; \
	compose() { docker compose --env-file "$$STUDYHUB_ENV_FILE" -p "$$project" -f compose.test.yml "$$@"; }; \
	trap 'compose down --volumes' EXIT; \
	compose up --wait postgres; \
	address=$$(compose port postgres 5432); \
	export DB_HOST=$${address%:*} DB_PORT=$${address##*:}; \
	$(PYTHON) -m alembic upgrade head; \
	$(PYTHON) -m alembic check; \
	STUDYHUB_TEST_RUN=1 $(PYTHON) -m pytest -v $(TEST_SRC)

.PHONY: ollama workers up stop-ollama down
ollama:
	python3 deploy/ollama_local.py

workers: ollama
	docker compose up --build --wait processing-worker llm-worker embedding-worker

up: ollama
	docker compose up --build --wait

stop-ollama:
	python3 deploy/ollama_local.py --stop

down:
	docker compose down
	$(MAKE) stop-ollama
