# Technical PRD: teacher availability & booking (no-DB slice)

## 1. Overview
A FastAPI service that, given a teacher's weekly availability rules, their existing bookings, and a date range, returns the free 30-minute slots a student could book — and lets a student book one without double-booking. Per the current decision, **there is no database**: teacher data lives in an in-memory store seeded from an adjacent JSON file (`app/data/teachers.json`). Postgres/Alembic are deferred; the store is behind a repository interface so a DB can drop in later with no controller changes.

## 2. Scope
- In scope:
  - Expand weekly recurring rules → concrete 30-min slots across a requested range, in UTC, honoring the teacher's IANA timezone (DST-correct).
  - Exclude slots overlapping existing bookings.
  - List free slots endpoint.
  - Book a slot endpoint with in-process no-double-booking guard + idempotent replay.
  - Conflict → return next open slot.
- Out of scope:
  - Any real database, Alembic, SQLAlchemy models. (Deferred, not removed from the design.)
  - Auth, payments, cancellation/reschedule, notifications, recurrence beyond weekly.
- The vertical slice built first: **`compute_free_slots(...)`** — the pure function that turns rules + bookings + range into the free-slot list. Endpoints wrap it; booking comes second.

## 3. Architecture summary
Follows Option A in [architecture.md](../architecture/architecture.md): compute-on-read, no materialized slots. The only change from that doc: the source of truth is an in-memory repository seeded from JSON instead of Postgres. Everything is synchronous — no workers, no events. Slot math is pure and timezone-aware; the booking write is the only mutating path and is guarded by a per-process lock keyed on `(teacher_id, start_at)`.

## 4. Data model
No SQL tables in this slice. Data is held in a repository module and seeded from an adjacent file. Structure below is the shape a future migration would mirror.

### repository  (app/controllers/repository.py)
In-memory store, module-level singleton, seeded once from `app/data/teachers.json` at import.
- `TeacherRecord` (frozen dataclass): `teacher_id: str`, `timezone: str`, `availability: tuple[AvailabilityRule, ...]`.
- `_teachers: dict[str, TeacherRecord]` keyed by `teacher_id`.
- `_bookings: dict[str, set[datetime]]` — teacher_id → set of UTC slot starts booked (seed + runtime). This set is the idempotency/uniqueness key surface.
- `_seed_bookings: dict[str, frozenset[datetime]]` — the subset that came from the seed file, i.e. bookings held by *other* students. Used to tell a lost race from an idempotent replay (see §6).
- `_lock: threading.Lock` — guards booking mutation.
- Functions: `get_teacher(teacher_id) -> TeacherRecord | None`, `list_bookings(teacher_id) -> set[datetime]` (returns a copy), `try_book(teacher_id, start_at: datetime) -> bool` (atomic claim; False if already taken — the guard), `was_seeded(teacher_id, start_at: datetime) -> bool` (True if the slot came from seed data), `reset()` (test helper; reseeds from JSON, discards runtime bookings).

### app/data/teachers.json  (seed data, adjacent file)
- Top-level `{"teachers": [...]}`. Each teacher:
- `teacher_id : str`
- `timezone : str` (IANA, e.g. "Europe/Chisinau")
- `availability : [{rule, day_of_week, start, end}]` (rule == "weekly")
- `bookings : [{start, end}]` (naive local datetimes, interpreted in teacher tz on load, stored as UTC). These model *other students'* existing bookings.

### future (deferred, documented only)
- `availability_rules(teacher_id, day_of_week, start_time, end_time)` — index on `teacher_id`.
- `bookings(teacher_id, start_at, end_at)` — **UNIQUE (teacher_id, start_at)** for exact no-double-booking + idempotency; index on `(teacher_id, start_at)`.
- Alembic migration: N/A this slice.

## 5. Schemas (app/schemas/scheduling.py)
- `AvailabilityRule`: `rule: Literal["weekly"]`, `day_of_week: Literal["monday"..."sunday"]`, `start: time`, `end: time`. Validation: `end > start`.
- `BookingRef`: `start: datetime`, `end: datetime`. Validation: `end > start`, both same day.
- `QueryRange`: `from_: date` (alias `"from"`), `to: date`. Validation: `to >= from_`, span ≤ 62 days (bound expansion cost).
- `FreeSlotsRequest`: `teacher_id: str`, `timezone: str`, `availability: list[AvailabilityRule]`, `bookings: list[BookingRef]`, `query_range: QueryRange`. Validation: `timezone` is a valid IANA name (via `zoneinfo`).
- `Slot`: `start: datetime`, `end: datetime` (UTC, tz-aware, serialized ISO-8601 with offset). Invariant: `end == start + 30min`, never zero-length. Carries a `json_schema_extra` example so `/docs` shows a real interval, not a `now()==now()` placeholder.
- `FreeSlotsResponse`: `teacher_id: str`, `slots: list[Slot]`, `count: int`.
- `BookRequest`: `teacher_id: str`, `start: datetime`. The client sends only `start` — slot length is fixed server-side at 30 min, so the caller cannot invent a length. A **naive** `start` is interpreted in the teacher's timezone (consistent with `compute_free_slots`); an aware one is converted to UTC downstream.
- `BookResponse`: `status: Literal["booked", "already_booked"]`, `slot: Slot`.
- `ConflictResponse`: `detail: str`, `next_available: Slot | None`.

Note: `BookingRef` (the existing-booking ref in `FreeSlotsRequest`) is also interpreted in the teacher timezone when tz-naive.

## 6. Controllers (app/controllers/scheduling.py)
### `compute_free_slots(req: FreeSlotsRequest) -> list[Slot]`  — FIRST SLICE
1. Resolve `tz = ZoneInfo(req.timezone)`.
2. For each date `d` in `[from_, to]`, find rules whose `day_of_week` matches `d`'s weekday.
3. For each matching rule, walk from `start` to `end` in 30-min steps; build local `datetime(d, step, tzinfo=tz)`; convert to UTC. Drop any step whose end exceeds the rule end (no partial slots).
4. Collect booked UTC starts from `req.bookings` (convert to UTC; a slot conflicts if its `[start,end)` overlaps any booking interval, not only exact-start match).
5. Emit slots not overlapping any booking, sorted by `start`, de-duplicated (overlapping rules on same day).
- Concurrency/idempotency: pure function, no shared state — safe to call concurrently.
- Failure handling: invalid tz → `ValueError` surfaced as 422 at router; empty availability → empty list (not an error).
- Transaction boundary: none (read-only, no I/O).

### `book_slot(teacher_id: str, start_at: datetime) -> BookResponse`  — SECOND
1. `teacher = repository.get_teacher(teacher_id)`; unknown teacher → raise `SlotNotBookableError`.
2. Convert `start_at` to UTC in the teacher's tz; validate it is a real, 30-min-aligned availability slot via `_is_available_slot` (reuses `compute_free_slots` over that single day, ignoring bookings). Not aligned/available → raise `SlotNotBookableError`.
3. `repository.try_book(teacher_id, start_utc)` — atomic under `_lock`: checks membership in the booked set and inserts in one critical section.
4. Won the claim (True) → `BookResponse(status="booked", ...)`.
5. Lost the claim (False): if `repository.was_seeded(...)` the slot is held by someone else → raise `SlotTakenError` carrying the next open slot; otherwise it is this caller's own prior booking replayed → `BookResponse(status="already_booked", ...)`.
- Concurrency guard: `repository.try_book` does `if start in set: return False; set.add(start); return True` inside `threading.Lock`. This is the in-memory analog of `INSERT ... ON CONFLICT DO NOTHING` + rowcount check. **Dedup key: `(teacher_id, start_at)`.**
- Idempotency / replay-vs-race: because `BookRequest` carries no `student_id` in this slice, the store distinguishes the two lost-claim cases by *origin* — seed bookings (`_seed_bookings`) are "someone else's" (→ 409), runtime bookings are "our own replay" (→ 200 `already_booked`). Limitation: without a caller identity, a second *distinct* student hitting a runtime-booked slot also reads as a replay. Production fix: carry `student_id` and decide by ownership. [ASSUMED for the no-auth slice]
- Next open slot: computed by `_next_available` scanning `compute_free_slots` forward up to `_NEXT_AVAILABLE_WINDOW_DAYS = 14` days (weekly rules can push the next slot up to a week out).
- Failure handling: unknown teacher / slot not aligned/available → `SlotNotBookableError` → 422; slot taken by another → `SlotTakenError` → 409 + `next_available`.
- Transaction boundary: the `try_book` critical section is the atomic unit.

## 7. Routers (app/routers/scheduling.py)
All routes are mounted under a `/v1` version prefix (router `prefix="/v1/scheduling"`).
- `POST /v1/scheduling/free-slots` → `compute_free_slots`
  - Request `FreeSlotsRequest` → Response `FreeSlotsResponse`.
  - 200 ok; 422 invalid timezone / range too large.
  - Note: stateless, cacheable; no auth in slice.
- `POST /v1/scheduling/bookings` → `book_slot`
  - Request `BookRequest` → Response `BookResponse`.
  - 201 booked; 200 already-booked (idempotent replay); 409 conflict + `ConflictResponse.next_available`; 422 slot not bookable.
  - Mapping: `SlotNotBookableError` → 422, `SlotTakenError` → 409 (JSONResponse with `ConflictResponse` body), success `status` sets 201 vs 200.
  - Note: dedup key `(teacher_id, start_at)`; a future `Idempotency-Key` header maps to the same guard.

Routers stay thin: parse/validate via schema, call controller, map exceptions to status codes. No business logic.

## 8. Events (if event-driven)
None. Fully synchronous; no message bus in this slice.

## 9. Migrations plan
N/A for this slice (no database). When Postgres is reintroduced:
1. `alembic revision --autogenerate -m "create availability_rules"` then `alembic upgrade head`.
2. `alembic revision --autogenerate -m "create bookings with unique(teacher_id,start_at)"`.

## 10. Test plan
- `tests/test_scheduling.py` (pytest):
  - Happy path: the given sample input → Monday 2026-06-01, 09:00 booked, expect free slots 09:30,10:00,10:30,11:00,11:30 (UTC-converted from Europe/Chisinau).
  - No-partial-slot: rule 09:00–09:40 yields only 09:00 (not 09:30).
  - Overlap exclusion: booking that partially overlaps a slot removes it.
  - DST correctness: a range crossing a DST change keeps 30-min UTC spacing / correct local wall times.
  - Book a free slot → 201 booked.
  - Booked slot is a real 30-min UTC interval: `start` = requested start normalized to UTC, `end = start + 30min`; assert `end - start == 30min` on every booking response (regression guard against zero-length / `now()` values).
  - Idempotent replay: `book_slot` same `(teacher_id, start_at)` twice → one entry in store, second returns already-booked (200).
  - Race/conflict: booking an already-taken (seeded) slot → 409 + correct `next_available`.
  - Not bookable: slot outside availability / not 30-min aligned / unknown teacher → 422.
  - Naive-datetime booking interpreted in teacher tz, matching the sample input.
  - Read/write agreement: after booking, `compute_free_slots` no longer returns that slot.
  - Validator paths: rule end-before-start, booking end-before-start, range span too large, invalid timezone.
  - Empty availability → empty list.
- Command: `pytest -q --cov=app --cov-report=term-missing` (`make test`). Scheduling schema/controller/router/repository at ~100%.

## 11. Build order
1. ✅ First slice (done): `compute_free_slots` + `FreeSlotsRequest/Response` schemas + `POST /v1/scheduling/free-slots` + tests (happy path, no-partial, overlap, DST, empty).
2. ✅ Booking slice (done): repository store + `book_slot` + `POST /v1/scheduling/bookings` + idempotent-replay & conflict tests.
3. Later: real Postgres + Alembic (`bookings` UNIQUE constraint), `student_id` on `BookRequest` (ownership-based idempotency), auth, cancellation, non-weekly recurrence.

## 12. Open questions / resolved
- RESOLVED: slot size fixed at 30 min (server-derived; client cannot set length).
- RESOLVED: any interval overlap with a booking excludes a slot (not only exact-start).
- RESOLVED: slot times returned in UTC, tz-aware ISO-8601.
- OPEN: no `student_id` in this slice, so replay-vs-race is decided by seed-vs-runtime origin (see §6). Add caller identity for real ownership-based idempotency.

## 13. Production notes
- Observability: structured logs at router boundary (request id, teacher_id, endpoint, latency, outcome) — never log student PII; counter for bookings/conflicts; slot-computation duration histogram.
- Security (minors' data): TLS in transit, encrypt at rest via managed KMS when DB lands, least privilege, audit read access, never log PII, no custom crypto.
- Scaling: first bottleneck is the in-process store + lock (single instance only). Scale-out step = move source of truth to Postgres and replace the `_lock`/`try_book` with `INSERT ... ON CONFLICT DO NOTHING` on `UNIQUE(teacher_id, start_at)`; services stay stateless behind a load balancer, pgbouncer for connections.
