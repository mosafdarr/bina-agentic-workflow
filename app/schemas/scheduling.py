"""Request/response contracts for scheduling. Validation happens here, at the edge.

External data is assumed hostile: timezone must be a real IANA name, ranges are
bounded, and interval fields must be ordered (end > start). Slot times are always
UTC, tz-aware, serialized ISO-8601 with offset.
"""

from datetime import date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator

DayOfWeek = Literal[
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]

MAX_RANGE_DAYS = 62


class AvailabilityRule(BaseModel):
    """One weekly recurring availability window in the teacher's local time."""

    rule: Literal["weekly"]
    day_of_week: DayOfWeek
    start: time
    end: time

    @model_validator(mode="after")
    def _end_after_start(self) -> "AvailabilityRule":
        if self.end <= self.start:
            raise ValueError("rule end must be after start")
        return self


class BookingRef(BaseModel):
    """An existing booking. Interpreted in the teacher timezone if tz-naive."""

    start: datetime
    end: datetime

    @model_validator(mode="after")
    def _valid_interval(self) -> "BookingRef":
        if self.end <= self.start:
            raise ValueError("booking end must be after start")
        if self.start.date() != self.end.date():
            raise ValueError("booking must start and end on the same day")
        return self


class QueryRange(BaseModel):
    """Inclusive date range to expand availability over. Bounded to cap cost."""

    from_: date = Field(alias="from")
    to: date

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _valid_span(self) -> "QueryRange":
        if self.to < self.from_:
            raise ValueError("range 'to' must be on or after 'from'")
        if (self.to - self.from_).days > MAX_RANGE_DAYS:
            raise ValueError(f"range span must be <= {MAX_RANGE_DAYS} days")
        return self


class FreeSlotsRequest(BaseModel):
    """Everything needed to compute free slots. No DB read; caller supplies data."""

    teacher_id: str
    timezone: str
    availability: list[AvailabilityRule]
    bookings: list[BookingRef] = Field(default_factory=list)
    query_range: QueryRange

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "teacher_id": "t_002",
                    "timezone": "America/New_York",
                    "availability": [
                        {
                            "rule": "weekly",
                            "day_of_week": "tuesday",
                            "start": "14:00",
                            "end": "17:00",
                        }
                    ],
                    "bookings": [{"start": "2026-07-07T14:00:00", "end": "2026-07-07T14:30:00"}],
                    "query_range": {"from": "2026-07-06", "to": "2026-07-12"},
                }
            ]
        }
    }

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"invalid IANA timezone: {v}") from exc
        return v


class Slot(BaseModel):
    """A bookable 30-minute slot. UTC, tz-aware.

    `end` is always `start + 30min`; a slot is never zero-length. The example
    below keeps Swagger from rendering a `now()==now()` placeholder.
    """

    start: datetime
    end: datetime

    model_config = {
        "json_schema_extra": {
            "examples": [{"start": "2026-07-06T06:30:00Z", "end": "2026-07-06T07:00:00Z"}]
        }
    }


class FreeSlotsResponse(BaseModel):
    teacher_id: str
    slots: list[Slot]
    count: int


class BookRequest(BaseModel):
    """A request to book one slot.

    The client sends only `start`; slot length is fixed server-side at 30 min,
    so the caller cannot invent a slot length. A naive `start` is interpreted in
    the teacher's timezone (consistent with `compute_free_slots`); an aware one
    is converted to UTC downstream.
    """

    teacher_id: str
    start: datetime

    model_config = {
        "json_schema_extra": {"examples": [{"teacher_id": "t_001", "start": "2026-07-06T09:30:00"}]}
    }


class BookResponse(BaseModel):
    status: Literal["booked", "already_booked"]
    slot: Slot

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "status": "booked",
                    "slot": {"start": "2026-07-06T06:30:00Z", "end": "2026-07-06T07:00:00Z"},
                }
            ]
        }
    }


class ConflictResponse(BaseModel):
    """Returned on a lost race: the requested slot is taken by someone else."""

    detail: str
    next_available: Slot | None

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "detail": "slot already booked",
                    "next_available": {
                        "start": "2026-07-06T07:00:00Z",
                        "end": "2026-07-06T07:30:00Z",
                    },
                }
            ]
        }
    }
