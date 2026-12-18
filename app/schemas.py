from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Annotated, Self
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
)

from studyhub_core.statuses import DeadlineStatus, FileStatus

if TYPE_CHECKING:
    from studyhub_core.models import Deadline


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class EmailRequest(ApiModel):
    email: EmailStr


class EmailPassword(EmailRequest):
    password: str = Field(min_length=8)


class EmailVerification(ApiModel):
    token: str = Field(min_length=1)


class CurrentUserOut(ApiModel):
    local_mode: bool = False
    id: UUID
    email: EmailStr


class TokenCreate(ApiModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    expires_in_days: int = Field(default=90, ge=1, le=365)


class TokenInfo(ApiModel):
    id: UUID
    name: str
    created_at: datetime
    expires_at: datetime


class TokenCreated(TokenInfo):
    token: str


class SubjectCreate(ApiModel):
    name: str = Field(min_length=1, max_length=255)


class SubjectOut(ApiModel):
    id: UUID
    name: str


class FileOut(ApiModel):
    id: UUID
    subject_id: UUID
    filename: str
    status: FileStatus
    doc_type: str | None
    error: str | None


class SummaryOut(ApiModel):
    text: str
    key_terms: list[str]


class DeadlineOut(ApiModel):
    id: UUID
    file_id: UUID | None
    subject_id: UUID
    title: str
    due_date: str | None
    date_note: str | None
    requirements: list[str]
    source_page: int | None = Field(ge=1)
    source_start_ms: int | None = Field(default=None, ge=0)
    source_end_ms: int | None = Field(default=None, ge=0)
    source_quote: str | None
    status: DeadlineStatus
    is_manual: bool
    related_files: list[FileOut]

    @classmethod
    def from_deadline(cls, deadline: Deadline, zone: ZoneInfo) -> Self:
        fields = {k: getattr(deadline, k) for k in cls.model_fields if k != "due_date"}
        return cls.model_validate({**fields, "due_date": deadline.due_date_iso(zone)})


class FileCard(ApiModel):
    file: FileOut
    summary: SummaryOut | None
    deadlines: list[DeadlineOut]


MaterialQuery = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]


class MaterialQuestion(ApiModel):
    question: MaterialQuery


class MaterialSource(ApiModel):
    number: int = Field(ge=1)
    file_id: UUID
    filename: str
    page: int | None = Field(default=None, ge=1)
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    excerpt: str


class SearchResults(ApiModel):
    sources: list[MaterialSource]
    unreadable_files: int = Field(ge=0)


class MaterialAnswer(SearchResults):
    answer: str | None


def validate_due_date(value: str) -> str:
    try:
        if "T" in value:
            datetime.fromisoformat(value)
        else:
            date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("Invalid calendar date or time") from error
    return value


# The UI reads fixed positions for the day and time. Reject compact ISO and week dates.
DueDate = Annotated[
    str,
    StringConstraints(
        max_length=64,
        pattern=(
            r"^[0-9]{4}-[0-9]{2}-[0-9]{2}"
            r"(T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?(Z|[+-][0-9]{2}:[0-5][0-9])?)?$"
        ),
    ),
    AfterValidator(validate_due_date),
]


class DeadlineUpdate(ApiModel):
    due_date: DueDate | None
    status: DeadlineStatus


class DeadlineCreate(ApiModel):
    subject_id: UUID
    file_id: UUID | None = None
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    due_date: DueDate | None = None
    requirements: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]] = (
        Field(default_factory=list, max_length=50)
    )
