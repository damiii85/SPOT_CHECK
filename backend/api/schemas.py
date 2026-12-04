"""HTTP request models used by the backend routes."""
import base64
import binascii
from datetime import date, time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from backend.agent.state import RentInput


Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ChatRequest(RequestModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: UUID | None = None
    rent_inputs: list[RentInput] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def unique_rents(self):
        if len({entry.candidate_id for entry in self.rent_inputs}) != len(self.rent_inputs):
            raise ValueError("Duplicate rent candidate")
        return self


class Visit(RequestModel):
    candidate_id: str = Field(min_length=1, max_length=80)
    date: date
    start_time: str | None = Field(default=None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    end_time: str | None = Field(default=None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")

    @model_validator(mode="after")
    def chronological(self):
        if (self.start_time is None) != (self.end_time is None):
            raise ValueError("Provide both visit times or neither")
        if self.start_time and self.end_time and time.fromisoformat(self.end_time) <= time.fromisoformat(self.start_time):
            raise ValueError("Visit end must follow start")
        return self


VisitStatus = Literal["scheduled", "in_progress", "completed"]
MAX_PHOTO_BYTES = 2 * 1024 * 1024
MAX_REPORT_PHOTO_BYTES = 8 * 1024 * 1024
PHOTO_PREFIXES = {
    "data:image/jpeg;base64": b"\xff\xd8\xff",
    "data:image/png;base64": b"\x89PNG\r\n\x1a\n",
    "data:image/webp;base64": b"RIFF",
}


def validate_photo(value: str) -> str:
    media, separator, encoded = value.partition(",")
    if not separator or media not in PHOTO_PREFIXES:
        raise ValueError("Use JPEG, PNG or WebP photos")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("Invalid photo encoding") from error
    if (len(data) > MAX_PHOTO_BYTES or not data.startswith(PHOTO_PREFIXES[media])
            or (media == "data:image/webp;base64" and data[8:12] != b"WEBP")):
        raise ValueError("Invalid photo or photo larger than 2 MiB")
    return value


Photo = Annotated[
    str, Field(max_length=4 * ((MAX_PHOTO_BYTES + 2) // 3) + 32), AfterValidator(validate_photo),
]


class ListingNote(RequestModel):
    title: str = Field(min_length=1, max_length=120)
    address: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=2000)
    photos: list[Photo] = Field(default_factory=list, max_length=3)


def validate_photo_budget(listings: list[ListingNote]) -> list[ListingNote]:
    total = 0
    for listing in listings:
        for photo in listing.photos:
            encoded = photo.split(",", 1)[1]
            total += len(encoded) * 3 // 4 - (len(encoded) - len(encoded.rstrip("=")))
    if total > MAX_REPORT_PHOTO_BYTES:
        raise ValueError("Report photos exceed 8 MiB")
    return listings


ListingNotes = Annotated[list[ListingNote], Field(max_length=10), AfterValidator(validate_photo_budget)]


class ReportCreate(RequestModel):
    run_id: UUID
    title: str = Field(min_length=1, max_length=120)
    memo: str | None = Field(default=None, max_length=2000)
    visit: Visit
    visit_status: VisitStatus = "scheduled"
    listings: ListingNotes = Field(default_factory=list)


class ReportUpdate(RequestModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    memo: str | None = Field(default=None, max_length=2000)
    visit: Visit | None = None
    visit_status: VisitStatus | None = None
    listings: ListingNotes | None = None

    @model_validator(mode="after")
    def valid_patch(self):
        if not self.model_fields_set or any(
            key in self.model_fields_set and getattr(self, key) is None
            for key in ("title", "visit", "visit_status", "listings")
        ):
            raise ValueError("Provide at least one valid field")
        return self


class LogEvent(BaseModel):
    session_id: UUID
    run_id: UUID
    sequence: int
    occurred_at: str
    type: str
    payload: dict


class ChatResult(BaseModel):
    session_id: UUID
    run_id: UUID
    status: str
    message: str
    conditions: dict | None
    candidates: list[dict]
    warnings: list[str]
    replan: list[dict]
    events: list[LogEvent]


class Report(BaseModel):
    report_id: UUID
    run_id: UUID
    title: str
    memo: str | None
    created_at: str
    updated_at: str
    visit: Visit
    visit_status: VisitStatus


class ReportDetail(Report):
    analysis: dict
    listings: list[ListingNote]


class ReportResult(BaseModel):
    report: ReportDetail
    conflicts: list[Report]


class ReportPage(BaseModel):
    items: list[Report]
    total: int


class LogSummary(BaseModel):
    session_id: UUID
    event_count: int
    updated_at: str


class LogPage(BaseModel):
    items: list[LogSummary]
    total: int


class LogDetail(BaseModel):
    session_id: UUID
    events: list[LogEvent]
