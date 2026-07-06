"""In-memory teacher store, seeded from an adjacent JSON file.

This is the no-DB stand-in for Postgres in this slice. It sits behind a small
function interface so a real database can drop in later with no controller
changes (the future shape is `availability_rules` + `bookings` with a
UNIQUE(teacher_id, start_at) constraint).

Booked slot starts are held as UTC, tz-aware datetimes. `try_book` is the only
mutating path and is guarded by a process-wide `threading.Lock`: it checks the
booked set and inserts in one critical section. This is the in-memory analog of
`INSERT ... ON CONFLICT DO NOTHING` + a rowcount check.

Dedup / uniqueness key: (teacher_id, start_at).

Seed bookings model *other students'* existing bookings. A booking created
through `try_book` at runtime models *this student's* own booking; that split
lets the controller tell a lost race (409) from an idempotent replay (200).
"""

import json
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.schemas.scheduling import AvailabilityRule

_UTC = ZoneInfo("UTC")
_DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "teachers.json"


@dataclass(frozen=True)
class TeacherRecord:
    """A teacher's identity, timezone, and weekly availability rules."""

    teacher_id: str
    timezone: str
    availability: tuple[AvailabilityRule, ...]


# Module-level singleton state. Seeded once on import; reset() reseeds for tests.
_teachers: dict[str, TeacherRecord] = {}
_bookings: dict[str, set[datetime]] = {}
_seed_bookings: dict[str, frozenset[datetime]] = {}
_lock = threading.Lock()


def _seed_utc_start(raw_start: str, tz: ZoneInfo) -> datetime:
    """Parse a seed booking start (naive local or aware) into a UTC start."""
    dt = datetime.fromisoformat(raw_start)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(_UTC)


def _load() -> None:
    """Load teachers + seed bookings from JSON. Validates data at the boundary."""
    data = json.loads(_DATA_FILE.read_text())
    teachers: dict[str, TeacherRecord] = {}
    bookings: dict[str, set[datetime]] = {}
    seed: dict[str, frozenset[datetime]] = {}
    for t in data["teachers"]:
        teacher_id = t["teacher_id"]
        tz = ZoneInfo(t["timezone"])
        rules = tuple(AvailabilityRule(**r) for r in t.get("availability", []))
        teachers[teacher_id] = TeacherRecord(teacher_id, t["timezone"], rules)
        starts = {_seed_utc_start(b["start"], tz) for b in t.get("bookings", [])}
        bookings[teacher_id] = set(starts)
        seed[teacher_id] = frozenset(starts)

    global _teachers, _bookings, _seed_bookings
    _teachers, _bookings, _seed_bookings = teachers, bookings, seed


def get_teacher(teacher_id: str) -> TeacherRecord | None:
    """Return the teacher record, or None if unknown."""
    return _teachers.get(teacher_id)


def list_bookings(teacher_id: str) -> set[datetime]:
    """Return a copy of the teacher's booked UTC slot starts."""
    return set(_bookings.get(teacher_id, set()))


def try_book(teacher_id: str, start_at: datetime) -> bool:
    """Atomically claim `start_at` for `teacher_id`.

    Returns True if the slot was free and is now booked, False if it was already
    taken. The check-and-insert happens in one critical section under `_lock`,
    the in-memory analog of INSERT ... ON CONFLICT DO NOTHING + rowcount check.
    """
    with _lock:
        booked = _bookings.setdefault(teacher_id, set())
        if start_at in booked:
            return False
        booked.add(start_at)
        return True


def was_seeded(teacher_id: str, start_at: datetime) -> bool:
    """True if `start_at` was booked in the seed data (i.e. by someone else)."""
    return start_at in _seed_bookings.get(teacher_id, frozenset())


def reset() -> None:
    """Test helper: reseed the store from JSON, discarding runtime bookings."""
    with _lock:
        _load()


# Seed the singleton at import time.
_load()
