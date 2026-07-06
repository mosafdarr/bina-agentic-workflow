"""Scheduling business logic.

The correctness hot-spot of the whole service: expanding weekly availability
rules into concrete 30-minute slots. All arithmetic is done in UTC to stay
DST-correct; local wall-clock times are only used at the edges (build the local
datetime for a step, then immediately convert to UTC).

`compute_free_slots` is a pure function: no I/O, no shared state, safe to call
concurrently. It reads only its argument.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.controllers import repository
from app.schemas.scheduling import (
    BookingRef,
    BookResponse,
    FreeSlotsRequest,
    QueryRange,
    Slot,
)

# How far forward to look for the next open slot on a booking conflict. Weekly
# rules can leave the next free slot up to a week out; 14 days is a safe bound.
_NEXT_AVAILABLE_WINDOW_DAYS = 14

SLOT_MINUTES = 30
SLOT_LENGTH = timedelta(minutes=SLOT_MINUTES)

# Map python weekday() (Mon=0) to the rule's day_of_week string.
_WEEKDAY_TO_NAME = {
    0: "monday",
    1: "tuesday",
    2: "wednesday",
    3: "thursday",
    4: "friday",
    5: "saturday",
    6: "sunday",
}


def _to_utc(dt: datetime, tz: ZoneInfo) -> datetime:
    """Return `dt` as a UTC, tz-aware datetime.

    Naive datetimes are interpreted in the teacher timezone; aware ones are
    converted. This keeps all downstream comparison in one frame (UTC).
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(ZoneInfo("UTC"))


def _booking_intervals(bookings: list[BookingRef], tz: ZoneInfo) -> list[tuple[datetime, datetime]]:
    """Existing bookings as UTC [start, end) intervals."""
    return [(_to_utc(b.start, tz), _to_utc(b.end, tz)) for b in bookings]


def _overlaps_any(
    start: datetime, end: datetime, intervals: list[tuple[datetime, datetime]]
) -> bool:
    """True if [start, end) overlaps any booking interval (not only exact start)."""
    return any(start < b_end and b_start < end for b_start, b_end in intervals)


def compute_free_slots(req: FreeSlotsRequest) -> list[Slot]:
    """Expand weekly rules -> free 30-min slots over the range, in UTC.

    Steps:
    1. Resolve the teacher timezone.
    2. For each date in [from, to], match rules on that weekday.
    3. Walk each rule start->end in 30-min steps; drop any step whose end
       exceeds the rule end (no partial slots).
    4. Convert each step to UTC and exclude it if it overlaps any booking.
    5. De-duplicate (overlapping rules on the same day) and sort by start.
    """
    tz = ZoneInfo(req.timezone)
    booked = _booking_intervals(req.bookings, tz)

    # Keyed by UTC start so overlapping rules on the same day collapse to one.
    slots_by_start: dict[datetime, Slot] = {}

    day = req.query_range.from_
    while day <= req.query_range.to:
        weekday_name = _WEEKDAY_TO_NAME[day.weekday()]
        for r in req.availability:
            if r.day_of_week != weekday_name:
                continue

            local_start = datetime.combine(day, r.start, tzinfo=tz)
            local_end = datetime.combine(day, r.end, tzinfo=tz)

            step_start = local_start
            while step_start + SLOT_LENGTH <= local_end:  # no partial slots
                step_end = step_start + SLOT_LENGTH
                utc_start = step_start.astimezone(ZoneInfo("UTC"))
                utc_end = step_end.astimezone(ZoneInfo("UTC"))
                if not _overlaps_any(utc_start, utc_end, booked):
                    slots_by_start[utc_start] = Slot(start=utc_start, end=utc_end)
                step_start = step_end
        day += timedelta(days=1)

    return [slots_by_start[k] for k in sorted(slots_by_start)]


class SlotNotBookableError(ValueError):
    """Raised when a requested start is not a real, 30-min-aligned availability slot."""


class SlotTakenError(Exception):
    """Raised when the requested slot was already claimed by someone else."""

    def __init__(self, next_available: Slot | None) -> None:
        super().__init__("slot already booked")
        self.next_available = next_available


def _availability_request(
    teacher: repository.TeacherRecord,
    bookings: list[BookingRef],
    from_: date,
    to: date,
) -> FreeSlotsRequest:
    """Build a FreeSlotsRequest from a stored teacher record over a date range."""
    return FreeSlotsRequest(
        teacher_id=teacher.teacher_id,
        timezone=teacher.timezone,
        availability=list(teacher.availability),
        bookings=bookings,
        query_range=QueryRange(from_=from_, to=to),
    )


def _is_available_slot(
    teacher: repository.TeacherRecord, start_utc: datetime, tz: ZoneInfo
) -> bool:
    """True if `start_utc` aligns to an availability slot (ignoring bookings)."""
    day = start_utc.astimezone(tz).date()
    req = _availability_request(teacher, [], day, day)
    return any(slot.start == start_utc for slot in compute_free_slots(req))


def _next_available(
    teacher: repository.TeacherRecord, start_utc: datetime, tz: ZoneInfo
) -> Slot | None:
    """First free slot strictly after `start_utc`, honoring current bookings."""
    day = start_utc.astimezone(tz).date()
    booking_refs = [
        BookingRef(start=s, end=s + SLOT_LENGTH)
        for s in repository.list_bookings(teacher.teacher_id)
    ]
    req = _availability_request(
        teacher, booking_refs, day, day + timedelta(days=_NEXT_AVAILABLE_WINDOW_DAYS)
    )
    for slot in compute_free_slots(req):
        if slot.start > start_utc:
            return slot
    return None


def book_slot(teacher_id: str, start_at: datetime) -> BookResponse:
    """Book one 30-min slot for a teacher, without double-booking.

    Steps:
    1. Resolve the teacher and validate `start_at` is a real, aligned free slot
       in their availability (a naive `start_at` is read in the teacher's tz).
    2. `repository.try_book` claims it atomically (dedup key: (teacher_id, start_at)).
    3. Won the claim -> "booked".
    4. Lost the claim: if the slot was seeded (held by someone else) raise
       SlotTakenError with the next open slot; otherwise it is our own prior
       booking replayed -> "already_booked" (idempotent, never a second booking).
    """
    teacher = repository.get_teacher(teacher_id)
    if teacher is None:
        raise SlotNotBookableError(f"unknown teacher: {teacher_id}")

    tz = ZoneInfo(teacher.timezone)
    start_utc = _to_utc(start_at, tz)
    slot = Slot(start=start_utc, end=start_utc + SLOT_LENGTH)

    if not _is_available_slot(teacher, start_utc, tz):
        raise SlotNotBookableError("start is not an available 30-minute slot")

    if repository.try_book(teacher_id, start_utc):
        return BookResponse(status="booked", slot=slot)

    if repository.was_seeded(teacher_id, start_utc):
        raise SlotTakenError(next_available=_next_available(teacher, start_utc, tz))

    return BookResponse(status="already_booked", slot=slot)
