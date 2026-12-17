import os
from functools import lru_cache
from pathlib import Path
from typing import Self
from zoneinfo import ZoneInfo

from pydantic import EmailStr, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file_encoding="utf-8",
        validate_by_name=True,
        extra="ignore",
        allow_inf_nan=False,
    )

    # PostgreSQL
    database_host: str = Field(validation_alias="DB_HOST")
    database_port: int = Field(validation_alias="DB_PORT", ge=1, le=65535)
    database_username: str = Field(validation_alias="DB_USERNAME")
    database_password: SecretStr = Field(validation_alias="DB_PASSWORD")
    database_name: str = Field(validation_alias="DB_NAME")
    test_postgres_url: SecretStr | None = None

    # Authentication
    app_host: str = "127.0.0.1"
    local_no_auth: bool = False
    mcp_allowed_hosts: str = ""
    session_ttl_seconds: int = Field(
        default=60 * 60 * 24 * 30,
        validation_alias="SESSION_TTL_SECONDS",
        gt=0,
    )
    verification_token_ttl_seconds: int = Field(
        default=60 * 60 * 24,
        validation_alias="VERIFICATION_TOKEN_TTL_SECONDS",
        gt=0,
    )
    cookie_secure: bool = Field(default=False, validation_alias="COOKIE_SECURE")

    # Mail
    emails_enabled: bool = Field(default=True, validation_alias="EMAILS_ENABLED")
    smtp_host: str = Field(default="localhost", validation_alias="SMTP_HOST")
    smtp_port: int = Field(default=1025, validation_alias="SMTP_PORT", ge=1, le=65535)
    smtp_username: str | None = Field(default=None, validation_alias="SMTP_USERNAME")
    smtp_password: SecretStr | None = Field(default=None, validation_alias="SMTP_PASSWORD")
    smtp_from_email: EmailStr = Field(
        default="noreply@studyhub.example.com", validation_alias="SMTP_FROM_EMAIL"
    )
    smtp_start_tls: bool = Field(default=True, validation_alias="SMTP_START_TLS")
    smtp_use_tls: bool = Field(default=False, validation_alias="SMTP_USE_TLS")
    smtp_timeout_seconds: float = Field(
        default=10.0,
        validation_alias="SMTP_TIMEOUT_SECONDS",
        gt=0,
    )

    # Storage
    storage_path: Path = Field(default=Path("uploads"), validation_alias="STORAGE_PATH")
    max_pdf_mib: int = Field(default=50, gt=0)
    max_recording_mib: int = Field(default=1024, gt=0)

    # Queue and synchronous agent requests
    worker_lease_seconds: int = Field(default=120, gt=0)
    worker_poll_seconds: float = Field(default=1, gt=0)
    worker_max_attempts: int = Field(default=3, gt=0)
    agent_sync_timeout_seconds: float = Field(default=90, gt=0)
    agent_poll_seconds: float = Field(default=1, gt=0)

    # LLM and retrieval
    openai_api_key: SecretStr | None = None
    openai_base_url: str = Field(default="http://localhost:11434/v1", min_length=1)
    model_name: str = Field(default="qwen2.5:latest", min_length=1)
    llm_temperature: float = Field(default=0, ge=0, le=2)
    llm_analysis_timeout_seconds: float = Field(default=120, gt=0)
    llm_analysis_retries: int = Field(default=1, ge=0)
    llm_chat_timeout_seconds: float = Field(default=90, gt=0)
    llm_chat_retries: int = Field(default=0, ge=0)
    llm_batch_chars: int = Field(default=10_000, gt=0)
    llm_batch_passages: int = Field(default=30, gt=0)
    rag_max_sources: int = Field(default=6, gt=0)

    ollama_url: str = Field(default="http://localhost:11434", min_length=1)
    embedding_model: str = Field(default="bge-m3", min_length=1, max_length=255)
    embedding_batch_size: int = Field(default=16, ge=1, le=128)
    embedding_timeout_seconds: float = Field(default=60, gt=0)
    rag_query_timeout_seconds: float = Field(default=5, gt=0)
    rag_min_similarity: float = Field(default=0.45, ge=0, le=1)

    # Extraction and OCR
    passage_length: int = Field(default=900, gt=0)
    passage_overlap: int = Field(default=150, ge=0)
    tessdata_prefix: str | None = None
    ocr_language: str = Field(default="rus+eng", min_length=1)
    ocr_dpi: int = Field(default=180, gt=0)

    # Speech recognition
    asr_language: str = Field(default="", validation_alias="ASR_LANGUAGE")
    asr_model: str = Field(default="small", min_length=1)
    asr_cpu_threads: int = Field(default=2, gt=0)
    asr_window_seconds: int = Field(default=300, gt=0)

    # Calendar
    calendar_timezone: ZoneInfo = ZoneInfo("Europe/Moscow")
    calendar_event_minutes: int = Field(default=60, gt=0)

    @field_validator(
        "smtp_username",
        "smtp_password",
        "openai_api_key",
        "test_postgres_url",
        "tessdata_prefix",
        mode="before",
    )
    @classmethod
    def empty_optional_values_are_absent(cls, value: object) -> object:
        return None if value == "" else value

    @model_validator(mode="after")
    def validate_settings(self) -> Self:
        if self.local_no_auth and self.app_host != "127.0.0.1":
            raise ValueError("LOCAL_NO_AUTH requires APP_HOST=127.0.0.1")
        if self.smtp_start_tls and self.smtp_use_tls:
            raise ValueError("SMTP_START_TLS and SMTP_USE_TLS cannot both be enabled")
        if self.passage_overlap >= self.passage_length:
            raise ValueError("PASSAGE_OVERLAP must be smaller than PASSAGE_LENGTH")
        return self

    def require_openai_api_key(self) -> SecretStr:
        if not self.openai_api_key:
            raise RuntimeError("Set OPENAI_API_KEY in the environment or in .env.")
        return self.openai_api_key

    @property
    def database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.database_username,
            password=self.database_password.get_secret_value(),
            host=self.database_host,
            port=self.database_port,
            database=self.database_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings(_env_file=os.environ.get("STUDYHUB_ENV_FILE", ".env"))
