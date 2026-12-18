from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from typing import NotRequired, TypedDict
from zoneinfo import ZoneInfo

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from studyhub_core.db import Base, relationship
from studyhub_core.statuses import DeadlineStatus, FileStatus, ProcessingStage

EMBEDDING_DIM = 1024


class MaterialPassage(TypedDict):
    text: str
    page: NotRequired[int]
    start_ms: NotRequired[int]
    end_ms: NotRequired[int]


def utcnow() -> datetime:
    return datetime.now(UTC)


deadline_related_files = Table(
    "deadline_related_files",
    Base.metadata,
    Column("deadline_id", Uuid, ForeignKey("deadlines.id", ondelete="CASCADE"), primary_key=True),
    Column("file_id", Uuid, ForeignKey("files.id", ondelete="CASCADE"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    is_verified: Mapped[bool] = mapped_column(default=False)
    verification_token: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    verification_token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    sessions: Mapped[list[UserSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    subjects: Mapped[list[Subject]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserSession(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(back_populates="sessions")


class Subject(Base):
    __tablename__ = "subjects"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped[User] = relationship(back_populates="subjects")
    files: Mapped[list[DocumentFile]] = relationship(
        back_populates="subject", cascade="all, delete-orphan"
    )


class DocumentFile(Base):
    __tablename__ = "files"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    subject_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("subjects.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str] = mapped_column(String(512))
    storage_key: Mapped[str] = mapped_column(String(1024), unique=True)
    upload_timezone: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[FileStatus] = mapped_column(
        Enum(FileStatus, native_enum=False, length=64, values_callable=list),
        default=FileStatus.UPLOADED,
    )
    processing_stage: Mapped[ProcessingStage | None] = mapped_column(
        Enum(ProcessingStage, native_enum=False, length=16, values_callable=list),
        default=ProcessingStage.EXTRACTION,
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    doc_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_key_terms: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    subject: Mapped[Subject] = relationship(back_populates="files")
    deadlines: Mapped[list[Deadline]] = relationship(
        back_populates="file",
        cascade="all, delete-orphan",
        foreign_keys="Deadline.file_id",
    )


Index(
    "ix_files_queue",
    DocumentFile.processing_stage,
    DocumentFile.created_at,
    DocumentFile.id,
    postgresql_where=DocumentFile.status.in_((FileStatus.UPLOADED, FileStatus.PROCESSING)),
)


class StoredPassage(Base):
    __tablename__ = "material_passages"
    __table_args__ = (UniqueConstraint("file_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    position: Mapped[int]
    content: Mapped[MaterialPassage] = mapped_column(JSONB)
    embedding: Mapped[list[float] | None] = mapped_column(VECTOR(EMBEDDING_DIM), deferred=True)
    embedding_model: Mapped[str | None] = mapped_column(String(255))
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Deadline(Base):
    __tablename__ = "deadlines"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    file_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("files.id", ondelete="CASCADE"), index=True, nullable=True
    )
    subject_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("subjects.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(512))
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_all_day: Mapped[bool] = mapped_column(default=False, server_default=false())
    date_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    requirements: Mapped[list[str]] = mapped_column(JSONB, default=list)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[DeadlineStatus] = mapped_column(
        Enum(DeadlineStatus, native_enum=False, length=64, values_callable=list)
    )
    is_manual: Mapped[bool] = mapped_column(default=False, server_default=false())
    date_edited: Mapped[bool] = mapped_column(default=False, server_default=false())

    file: Mapped[DocumentFile | None] = relationship(
        back_populates="deadlines", foreign_keys=[file_id]
    )
    related_files: Mapped[list[DocumentFile]] = relationship(secondary=deadline_related_files)

    def due_date_iso(self, zone: ZoneInfo) -> str | None:
        if self.due_date is None:
            return None
        if self.is_all_day:
            return self.due_date.astimezone(UTC).date().isoformat()
        return self.due_date.astimezone(zone).isoformat()

    def set_due_date(self, value: date | datetime | str | None, zone: ZoneInfo) -> None:
        if isinstance(value, str):
            value = datetime.fromisoformat(value) if "T" in value else date.fromisoformat(value)
        # Keep calendar dates independent of timezone changes and distinct from midnight.
        self.is_all_day = value is not None and not isinstance(value, datetime)
        if value is None:
            self.due_date = None
        elif isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=zone)
            self.due_date = value
        else:
            self.due_date = datetime.combine(value, time.min, tzinfo=UTC)


class AccountToken(Base):
    __tablename__ = "account_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
