from datetime import UTC, datetime

from pydantic import NaiveDatetime
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Call(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    call_sid: str = Field(index=True)
    channel: str  # phone | sim | eval
    caller_phone: str = ""
    started_at: NaiveDatetime = Field(default_factory=utcnow, index=True)
    ended_at: NaiveDatetime | None = None
    outcome: str = "in_progress"
    transfer_reason: str = ""


class Turn(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    call_id: int = Field(foreign_key="call.id", index=True)
    role: str  # caller | agent
    text: str
    confidence: float | None = None
    llm_first_token_ms: int | None = None
    first_audio_ms: int | None = None
    total_ms: int | None = None
    interrupted: bool = False
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class ToolCall(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    call_id: int = Field(foreign_key="call.id", index=True)
    name: str
    arguments: str
    result: str
    ok: bool
    duration_ms: int
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Booking(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    call_id: int | None = Field(default=None, foreign_key="call.id", index=True)
    name: str
    phone: str
    service_id: str
    starts_at: NaiveDatetime = Field(index=True)  # business local time
    ends_at: NaiveDatetime
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class BookingSlot(SQLModel, table=True):
    """One row per occupied slot per seat. The primary key makes double booking impossible."""

    slot_start: NaiveDatetime = Field(primary_key=True)
    seat: int = Field(primary_key=True)
    booking_id: int = Field(foreign_key="booking.id", index=True)


class Message(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    call_id: int | None = Field(default=None, foreign_key="call.id", index=True)
    name: str
    phone: str
    message: str
    created_at: NaiveDatetime = Field(default_factory=utcnow)
