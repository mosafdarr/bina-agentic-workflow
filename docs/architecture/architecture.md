# Architecture: teacher availability & booking

> **Implementation status (as built):** Option A, no database. The source of truth in the current build is an in-memory store (`app/controllers/repository.py`) seeded at import from `app/data/teachers.json`. The booking guard is a process-wide `threading.Lock` around a check-and-insert on a booked-set — the in-memory analog of `INSERT ... ON CONFLICT DO NOTHING`. Postgres + `UNIQUE(teacher_id, start_at)` (below) is the production target, deferred. The store sits behind a small function interface so the swap needs no controller changes.

## Background
- Computes bookable 30-min slots from a teacher's recurring availability minus existing bookings, and lets students book a slot without double-booking.
- Constraints:
  - Postgres is the production source of truth; caches disposable. (Current build: in-memory JSON-seeded store — see status note above.)
  - Booking is 1:1 (one student per slot); no double-booking allowed.
  - Children's data is PII: minimize storage, never log it.
- Assumptions:
  - Availability is entered manually as weekly rules; timezone is per-teacher (IANA), stored/computed in UTC. [ASSUMED]
  - On booking conflict, return the next open slot. [ASSUMED]
  - Scale ~10k users; slot computation is read-heavy, cheap per call. [ASSUMED]

## Options + trade-offs
A. Compute-on-read: store rules + bookings only; expand rules → slots per request, subtract booked. Book = insert guarded by a unique constraint.
B. Materialized slots: a background job expands rules into a `slots` table; students book by flipping a slot row's status.

| | A | B |
|---|---|---|
| Complexity | low — pure function, 2 tables | high — job, slots table, drift/backfill |
| Scales to | fine at 10k; range queries bounded | better for huge fan-out reads, calendar UIs |
| Speed to build | hours | days |

## Pick
**A** because at 10k users the requested range is small (days/weeks) and slot expansion is a cheap in-memory computation — no need to materialize. A unique constraint on `(teacher_id, start_at)` in `bookings` gives exact no-double-booking for free. Risk: rule expansion logic (DST, overlaps, partial slots) is the correctness hot-spot → cover with table-driven unit tests; do all math in UTC.

## Diagram
```
Student/Teacher
     |  HTTP (routes under /v1)
     v
[FastAPI router /v1] -> [controller: expand rules, subtract bookings]
     |                         |
     |  book (try_book         v
     |   under Lock)     in-memory repository  <- seeded from teachers.json
     v                   (future: [availability_rules] [bookings] in Postgres)
 slot list / booking result
```

## What breaks and how I handle it
- Same booking request twice (retry) → dedup on `(teacher_id, start_at)`; the second `try_book` is a no-op (returns `already_booked`, 200). Current build tells this from a lost race by booking origin (seed vs runtime); production keys it on `student_id` ownership.
- Two students race for the last slot → single atomic check-and-insert under `_lock` (future: `INSERT ... ON CONFLICT DO NOTHING` + `rowcount`). Loser gets 409 + next open slot.
- Rule/booking data drift → none to sync; slots are derived on read, never stored, so nothing can go stale.
- No open slot in range → return empty list (not an error).

## Delivery + data
- Booking write is atomic under a process-wide lock (future: Postgres unique constraint); consumers idempotent. Dedup key: `(teacher_id, start_at)`.
- Current source of truth: in-memory store seeded from `teachers.json`. Production: Postgres; any cache (e.g. hot slot lists) is disposable and TTL'd.
- Minors' data: TLS in transit, encrypt at rest (managed KMS), least privilege, audit reads, no PII in logs, no custom crypto.
