from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.services import material_qa
from studyhub_core.config import get_settings
from workers import analysis
from workers.extraction import pdf_reader


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


async def test_chat_and_worker_share_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("STUDYHUB_ENV_FILE")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    Path(".env").write_text(
        "DB_HOST=localhost\nDB_PORT=5432\nDB_USERNAME=mock\nDB_PASSWORD=mock\nDB_NAME=mock\n"
        "OPENAI_API_KEY=test-secret\nOPENAI_BASE_URL=http://mock/v1\nMODEL_NAME=from-file\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MODEL_NAME", "from-environment")
    monkeypatch.setenv("LLM_CHAT_TIMEOUT_SECONDS", "12")
    monkeypatch.setenv("LLM_ANALYSIS_TIMEOUT_SECONDS", "34")
    settings = get_settings()
    assert settings is get_settings()
    assert settings.require_openai_api_key().get_secret_value() == "test-secret"
    assert "test-secret" not in repr(settings)

    model = Mock()
    model.return_value.ainvoke = AsyncMock(
        side_effect=[
            Mock(text="Answer [1]"),
            Mock(text='{"doc_type":"lecture","summary":"ok","key_terms":[],"deadlines":[]}'),
        ]
    )
    monkeypatch.setattr(material_qa, "ChatOpenAI", model)
    monkeypatch.setattr(analysis, "ChatOpenAI", model)
    await material_qa.generate_answer("Question", [])
    await analysis.analyse([{"text": "source", "page": 1}])

    chat, analysis_call = model.call_args_list
    assert (chat.kwargs["timeout"], analysis_call.kwargs["timeout"]) == (12, 34)
    for call in (chat, analysis_call):
        assert call.kwargs["model"] == "from-environment"
        assert call.kwargs["api_key"] is settings.openai_api_key
        assert call.kwargs["base_url"] == "http://mock/v1"


def test_selected_env_file_does_not_merge_local_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WORKER_LEASE_SECONDS", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    Path(".env").write_text("WORKER_LEASE_SECONDS=0\nSMTP_HOST=local.example.com\n")
    assert get_settings().smtp_host == "smtp.example.com"


def test_settings_rejects_conflicting_smtp_tls_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_START_TLS", "true")
    monkeypatch.setenv("SMTP_USE_TLS", "true")
    with pytest.raises(ValueError, match="cannot both be enabled"):
        get_settings()


def test_settings_treats_empty_smtp_credentials_as_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_USERNAME", "")
    monkeypatch.setenv("SMTP_PASSWORD", "")
    settings = get_settings()
    assert settings.smtp_username is None
    assert settings.smtp_password is None


def test_ocr_and_workers_do_not_require_llm_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("WORKER_LEASE_SECONDS", "45")
    monkeypatch.setenv("TESSDATA_PREFIX", "/custom/tessdata")
    monkeypatch.setenv("OCR_LANGUAGE", "eng")
    monkeypatch.setenv("OCR_DPI", "200")
    settings = get_settings()
    assert settings.worker_lease_seconds == 45
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        settings.require_openai_api_key()

    page = Mock()
    page.get_text.side_effect = ["", "OCR text"]
    assert pdf_reader._page_text(page) == "OCR text"
    page.get_textpage_ocr.assert_called_once_with(
        language="eng", dpi=200, full=True, tessdata="/custom/tessdata"
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WORKER_MAX_ATTEMPTS", "0"),
        ("WORKER_POLL_SECONDS", "0"),
        ("WORKER_LEASE_SECONDS", "-1"),
        ("PASSAGE_OVERLAP", "900"),
        ("ASR_CPU_THREADS", "0"),
        ("LLM_ANALYSIS_RETRIES", "-1"),
    ],
)
def test_invalid_settings_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv("PASSAGE_LENGTH", "900")
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        get_settings()


def test_local_mode_requires_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_NO_AUTH", "true")
    monkeypatch.setenv("APP_HOST", "0.0.0.0")
    with pytest.raises(ValidationError, match="LOCAL_NO_AUTH requires APP_HOST"):
        get_settings()
    monkeypatch.setenv("APP_HOST", "127.0.0.1")
    assert get_settings().local_no_auth
