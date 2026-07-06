"""Tests for the free-slot computation slice.

Covers: happy path (with UTC conversion), no-partial-slot, interval overlap
exclusion, DST correctness, and empty availability. All math is checked in UTC.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.controllers import repository
from app.controllers.scheduling import compute_free_slots
from app.main import app
from app.schemas.scheduling import (
    AvailabilityRule,
    BookingRef,
    FreeSlotsRequest,
    QueryRange,
)

CHISINAU = "Europe/Chisinau"


def _utc(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=UTC)


def _req(availability, bookings, from_, to, tz=CHISINAU):
    return FreeSlotsRequest(
        teacher_id="T1",
        timezone=tz,
        availability=availability,
        bookings=bookings,
        query_range=QueryRange(from_=from_, to=to),
    )


def test_happy_path_sample_input():
    # Monday 2026-06-01, 09:00-12:00 in Europe/Chisinau (summer, UTC+3).
    # 09:00 is booked, so expect 09:30..11:30 local -> 06:30..08:30 UTC.
    rule = AvailabilityRule(rule="weekly", day_of_week="monday", start="09:00", end="12:00")
    booking = BookingRef(
        start=datetime(2026, 6, 1, 9, 0, tzinfo=ZoneInfo(CHISINAU)),
        end=datetime(2026, 6, 1, 9, 30, tzinfo=ZoneInfo(CHISINAU)),
    )
    slots = compute_free_slots(_req([rule], [booking], "2026-06-01", "2026-06-01"))

    starts = [s.start for s in slots]
    assert starts == [
        _utc(2026, 6, 1, 6, 30),
        _utc(2026, 6, 1, 7, 0),
        _utc(2026, 6, 1, 7, 30),
        _utc(2026, 6, 1, 8, 0),
        _utc(2026, 6, 1, 8, 30),
    ]
    # Each slot is exactly 30 minutes.
    assert all((s.end - s.start).total_seconds() == 1800 for s in slots)


def test_no_partial_slot():
    # 09:00-09:40 fits only one full 30-min slot (09:00-09:30); 09:30-10:00 overflows.
    rule = AvailabilityRule(rule="weekly", day_of_week="monday", start="09:00", end="09:40")
    slots = compute_free_slots(_req([rule], [], "2026-06-01", "2026-06-01"))
    assert len(slots) == 1
    assert slots[0].start == _utc(2026, 6, 1, 6, 0)


def test_overlap_excludes_partially_covered_slots():
    # Rule 09:00-11:00 -> slots at 09:00, 09:30, 10:00, 10:30 (local).
    # Booking 09:45-10:15 overlaps 09:30 and 10:00 slots (interval, not exact start).
    rule = AvailabilityRule(rule="weekly", day_of_week="monday", start="09:00", end="11:00")
    booking = BookingRef(
        start=datetime(2026, 6, 1, 9, 45, tzinfo=ZoneInfo(CHISINAU)),
        end=datetime(2026, 6, 1, 10, 15, tzinfo=ZoneInfo(CHISINAU)),
    )
    slots = compute_free_slots(_req([rule], [booking], "2026-06-01", "2026-06-01"))
    starts = [s.start for s in slots]
    assert starts == [_utc(2026, 6, 1, 6, 0), _utc(2026, 6, 1, 7, 30)]  # 09:00 and 10:30 local


def test_dst_keeps_local_wall_time_and_shifts_utc():
    # EU summer time starts Sun 2026-03-29. Chisinau: UTC+2 before, UTC+3 after.
    # A Monday 10:00-10:30 rule keeps local 10:00, but UTC moves 08:00 -> 07:00.
    rule = AvailabilityRule(rule="weekly", day_of_week="monday", start="10:00", end="10:30")
    slots = compute_free_slots(_req([rule], [], "2026-03-23", "2026-03-30"))
    starts = [s.start for s in slots]
    assert starts == [
        _utc(2026, 3, 23, 8, 0),  # before DST: UTC+2
        _utc(2026, 3, 30, 7, 0),  # after DST:  UTC+3
    ]
    # Local wall time is identical on both days.
    local = [s.start.astimezone(ZoneInfo(CHISINAU)).time().isoformat() for s in slots]
    assert local == ["10:00:00", "10:00:00"]


def test_empty_availability_returns_empty():
    slots = compute_free_slots(_req([], [], "2026-06-01", "2026-06-07"))
    assert slots == []


def test_router_free_slots_endpoint():
    client = TestClient(app)
    body = {
        "teacher_id": "T1",
        "timezone": CHISINAU,
        "availability": [
            {"rule": "weekly", "day_of_week": "monday", "start": "09:00", "end": "12:00"}
        ],
        "bookings": [{"start": "2026-06-01T09:00:00+03:00", "end": "2026-06-01T09:30:00+03:00"}],
        "query_range": {"from": "2026-06-01", "to": "2026-06-01"},
    }
    resp = client.post("/v1/scheduling/free-slots", json=body)
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == 5
    assert data["slots"][0]["start"] == "2026-06-01T06:30:00Z"


def test_router_rejects_invalid_timezone():
    client = TestClient(app)
    body = {
        "teacher_id": "T1",
        "timezone": "Mars/Phobos",
        "availability": [],
        "bookings": [],
        "query_range": {"from": "2026-06-01", "to": "2026-06-01"},
    }
    resp = client.post("/v1/scheduling/free-slots", json=body)
    assert resp.status_code == 422


# --- Slice 2: booking -------------------------------------------------------
#
# Seed (app/data/teachers.json): teacher t_001, Europe/Chisinau, weekly Monday
# 09:00-12:00, with Monday 2026-07-06 09:00 already booked. July => Chisinau is
# UTC+3, so local 09:00 == 06:00 UTC, local 09:30 == 06:30 UTC. Other booking
# tests use a free Monday slot and do not depend on the seeded booking.

TEACHER = "t_001"


@pytest.fixture(autouse=True)
def _reset_store():
    """Every test starts from the JSON seed; runtime bookings are discarded."""
    repository.reset()
    yield
    repository.reset()


def _book(client, start):
    return client.post("/v1/scheduling/bookings", json={"teacher_id": TEACHER, "start": start})


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _assert_real_30min_slot(slot: dict) -> None:
    """Regression guard: a booked slot must be a real 30-min UTC interval.

    Fails loudly if the response ever regresses to a zero-length slot or a
    datetime.now()-style value (start == end), which is the bug this guards.
    """
    start = _parse_utc(slot["start"])
    end = _parse_utc(slot["end"])
    assert start != end, f"slot is zero-length: start == end == {slot['start']}"
    assert end - start == timedelta(minutes=30), f"slot is not a 30-min interval: {slot}"


def test_book_free_slot_returns_201_booked():
    client = TestClient(app)
    resp = _book(client, "2026-06-01T09:30:00")  # naive -> teacher tz
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "booked"
    assert data["slot"]["start"] == "2026-06-01T06:30:00Z"
    assert data["slot"]["end"] == "2026-06-01T07:00:00Z"
    _assert_real_30min_slot(data["slot"])


def test_booked_slot_is_real_interval_not_now():
    # Regression: the returned slot must be the requested start normalized to UTC,
    # with end = start + 30min -- never datetime.now() and never zero-length.
    client = TestClient(app)
    resp = _book(client, "2026-06-01T10:30:00")  # 10:30 Chisinau (UTC+3) -> 07:30 UTC
    assert resp.status_code == 201
    slot = resp.json()["slot"]
    assert slot["start"] == "2026-06-01T07:30:00Z"
    assert slot["end"] == "2026-06-01T08:00:00Z"
    _assert_real_30min_slot(slot)


def test_idempotent_replay_returns_already_booked_once_in_store():
    client = TestClient(app)
    first = _book(client, "2026-06-01T09:30:00")
    assert first.status_code == 201
    _assert_real_30min_slot(first.json()["slot"])

    second = _book(client, "2026-06-01T09:30:00")
    assert second.status_code == 200
    assert second.json()["status"] == "already_booked"
    _assert_real_30min_slot(second.json()["slot"])

    # Dedup key (teacher_id, start_at): exactly one entry for that start.
    booked = repository.list_bookings(TEACHER)
    start_utc = datetime(2026, 6, 1, 6, 30, tzinfo=UTC)
    assert start_utc in booked
    assert sum(1 for s in booked if s == start_utc) == 1


def test_booking_a_taken_slot_returns_409_with_next_available():
    client = TestClient(app)
    # Monday 2026-07-06 09:00 is booked in the seed (another student). Racing for it loses.
    resp = _book(client, "2026-07-06T09:00:00")
    assert resp.status_code == 409
    body = resp.json()
    assert body["next_available"]["start"] == "2026-07-06T06:30:00Z"  # 09:30 local
    _assert_real_30min_slot(body["next_available"])


def test_next_available_is_none_when_window_fully_booked():
    # White-box: book every free slot in the look-ahead window, then the next
    # open slot after the seeded 09:00 is None (covers the empty-forward path).
    from app.controllers import scheduling as ctrl

    teacher = repository.get_teacher(TEACHER)
    tz = ZoneInfo(teacher.timezone)
    start_utc = datetime(2026, 6, 1, 6, 0, tzinfo=UTC)  # 09:00 local, seeded

    req = ctrl._availability_request(
        teacher,
        [],
        start_utc.astimezone(tz).date(),
        start_utc.astimezone(tz).date() + timedelta(days=ctrl._NEXT_AVAILABLE_WINDOW_DAYS),
    )
    for slot in compute_free_slots(req):
        repository.try_book(TEACHER, slot.start)

    assert ctrl._next_available(teacher, start_utc, tz) is None


def test_booking_unaligned_start_returns_422():
    client = TestClient(app)
    resp = _book(client, "2026-06-01T09:15:00")  # not on a 30-min boundary
    assert resp.status_code == 422


def test_booking_outside_availability_returns_422():
    client = TestClient(app)
    resp = _book(client, "2026-06-01T13:00:00")  # after the 09:00-12:00 window
    assert resp.status_code == 422


def test_naive_start_interpreted_in_teacher_timezone():
    client = TestClient(app)
    resp = _book(client, "2026-06-01T10:00:00")  # local Chisinau -> 07:00 UTC
    assert resp.status_code == 201
    assert resp.json()["slot"]["start"] == "2026-06-01T07:00:00Z"
    _assert_real_30min_slot(resp.json()["slot"])


def test_read_and_write_agree_slot_gone_after_booking():
    client = TestClient(app)
    assert _book(client, "2026-06-01T10:00:00").status_code == 201

    # Read the free slots straight from the repository's booked set: the slot we
    # just wrote must no longer appear.
    refs = [
        BookingRef(start=s, end=s + timedelta(minutes=30))
        for s in repository.list_bookings(TEACHER)
    ]
    req = FreeSlotsRequest(
        teacher_id=TEACHER,
        timezone=CHISINAU,
        availability=[
            AvailabilityRule(rule="weekly", day_of_week="monday", start="09:00", end="12:00")
        ],
        bookings=refs,
        query_range=QueryRange(from_="2026-06-01", to="2026-06-01"),
    )
    starts = {s.start for s in compute_free_slots(req)}
    assert datetime(2026, 6, 1, 7, 0, tzinfo=UTC) not in starts  # 10:00 local now taken


def test_unknown_teacher_returns_422():
    client = TestClient(app)
    resp = client.post(
        "/v1/scheduling/bookings",
        json={"teacher_id": "nope", "start": "2026-06-01T09:30:00"},
    )
    assert resp.status_code == 422


# --- Schema validators (boundary) ------------------------------------------


def test_rule_end_before_start_rejected():
    with pytest.raises(ValueError, match="end must be after start"):
        AvailabilityRule(rule="weekly", day_of_week="monday", start="10:00", end="09:00")


def test_booking_end_before_start_rejected():
    with pytest.raises(ValueError, match="end must be after start"):
        BookingRef(
            start=datetime(2026, 6, 1, 10, 0),
            end=datetime(2026, 6, 1, 9, 0),
        )


def test_booking_spanning_days_rejected():
    with pytest.raises(ValueError, match="same day"):
        BookingRef(
            start=datetime(2026, 6, 1, 23, 45),
            end=datetime(2026, 6, 2, 0, 15),
        )


def test_query_range_span_too_large_rejected():
    with pytest.raises(ValueError, match="days"):
        QueryRange(from_="2026-01-01", to="2026-12-31")


def test_query_range_to_before_from_rejected():
    with pytest.raises(ValueError, match="on or after"):
        QueryRange(from_="2026-06-02", to="2026-06-01")


def test_free_slots_request_invalid_timezone_rejected():
    with pytest.raises(ValueError, match="invalid IANA timezone"):
        FreeSlotsRequest(
            teacher_id="T1",
            timezone="Mars/Phobos",
            availability=[],
            bookings=[],
            query_range=QueryRange(from_="2026-06-01", to="2026-06-01"),
        )
