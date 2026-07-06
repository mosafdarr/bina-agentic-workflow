# Scheduling Service — Interviewer Report

A FastAPI service that turns a teacher's recurring weekly availability into concrete, bookable 30-minute slots and lets a student book one without double-booking.

---

## 1. What it does
- **List free slots**: given weekly rules + existing bookings + a date range, return the open 30-min slots (in UTC).
- **Book a slot**: claim one slot atomically; safe under concurrent requests; conflict returns the next open slot.
- Timezone-aware and DST-correct: rules are local wall-clock, all math is done in UTC.

## 2. Architecture (one line)
Compute-on-read: store only rules + bookings, expand rules → slots on each request, subtract booked ones. No materialized slot table.

```
Student/Teacher --HTTP /v1--> [router: thin]
                                 |
                                 v
                    [controller: expand rules − subtract bookings]
                       |                         |
                  try_book() under Lock     in-memory repository
                       v                    (seeded from teachers.json)
                 slot list / booking result
```

**Why**: at ~10k users the requested range is small, so expansion is cheap in memory — no precompute needed. Chosen over a materialized-slots design (a background job filling a `slots` table) which adds drift/backfill complexity for no benefit at this scale. Full trade-off in [architecture.md](architecture/architecture.md).

## 3. Endpoints (prefix `/v1/scheduling`)

### `POST /free-slots` → 200
Request example:
```json
{
  "teacher_id": "t_002",
  "timezone": "America/New_York",
  "availability": [
    {"rule": "weekly", "day_of_week": "tuesday", "start": "14:00", "end": "17:00"}
  ],
  "bookings": [{"start": "2026-07-07T14:00:00", "end": "2026-07-07T14:30:00"}],
  "query_range": {"from": "2026-07-06", "to": "2026-07-12"}
}
```

**Request body** (`FreeSlotsRequest`):

| Field | Type | Required | Meaning / rules |
|---|---|---|---|
| `teacher_id` | string | yes | Teacher identifier, echoed back in the response. |
| `timezone` | string | yes | Teacher's IANA timezone (e.g. `Europe/Chisinau`). Rejected (422) if not a real IANA name. |
| `availability` | array<AvailabilityRule> | yes | Weekly recurring availability windows. |
| `bookings` | array<BookingRef> | no (default `[]`) | Existing bookings to subtract from the slots. |
| `query_range` | QueryRange | yes | Inclusive date range to expand the rules over. |

**`AvailabilityRule`** (one item of `availability`):

| Field | Type | Meaning / rules |
|---|---|---|
| `rule` | string enum | Only `"weekly"` supported. |
| `day_of_week` | string enum | `monday`…`sunday`. |
| `start` | time `HH:MM` | Window start, teacher's local wall-clock time. |
| `end` | time `HH:MM` | Window end, local. Must be **after** `start`. |

**`BookingRef`** (one item of `bookings`):

| Field | Type | Meaning / rules |
|---|---|---|
| `start` | datetime | Booking start. Naive value is read in the teacher's timezone. |
| `end` | datetime | Booking end. Must be **after** `start` and on the **same day**. |

**`QueryRange`**:

| Field | Type | Meaning / rules |
|---|---|---|
| `from` | date `YYYY-MM-DD` | Inclusive first day. |
| `to` | date `YYYY-MM-DD` | Inclusive last day. Must be `>= from`; span capped at **62 days**. |

**Response** (`FreeSlotsResponse`, 200):

| Field | Type | Meaning |
|---|---|---|
| `teacher_id` | string | Echoed from the request. |
| `slots` | array<Slot> | Free 30-min slots, sorted by start, de-duplicated. |
| `count` | integer | `len(slots)` — convenience count. |

**`Slot`** (one item of `slots`, also used in booking responses):

| Field | Type | Meaning |
|---|---|---|
| `start` | datetime (UTC) | Slot start, tz-aware ISO-8601 with `Z` offset. |
| `end` | datetime (UTC) | Slot end = `start + 30min`. |

---

### `POST /bookings`
Request example: `{ "teacher_id": "t_001", "start": "2026-07-06T09:30:00" }`

**Request body** (`BookRequest`):

| Field | Type | Required | Meaning / rules |
|---|---|---|---|
| `teacher_id` | string | yes | Must exist in the seed store, else 422. |
| `start` | datetime | yes | Slot start. **Only `start` is sent** — length is fixed server-side at 30 min so the client cannot invent one. A naive value is interpreted in the teacher's timezone. |

**Responses:**

| Scenario | Status | Schema | Body fields |
|---|---|---|---|
| Slot free, claimed | **201** | `BookResponse` | `status:"booked"`, `slot` |
| Same request replayed | **200** | `BookResponse` | `status:"already_booked"`, `slot` |
| Slot taken by another | **409** | `ConflictResponse` | `detail`, `next_available` |
| Not a real 30-min slot / unknown teacher | **422** | error | `detail` |

**`BookResponse`** (200 / 201):

| Field | Type | Meaning |
|---|---|---|
| `status` | string enum | `"booked"` (new) or `"already_booked"` (idempotent replay). |
| `slot` | Slot | The booked slot (UTC start/end). |

**`ConflictResponse`** (409):

| Field | Type | Meaning |
|---|---|---|
| `detail` | string | Human-readable conflict reason. |
| `next_available` | Slot \| null | Next open slot after the requested one; `null` if none within the 14-day look-ahead. |

## 4. How data is stored
- **No database** (deliberate for this exercise). Source of truth is an in-memory repository (`app/controllers/repository.py`) seeded at startup from `app/data/teachers.json`.
- The store sits behind a small function interface (`get_teacher`, `list_bookings`, `try_book`, `was_seeded`, `reset`), so **Postgres can drop in later with no controller changes**.
- **No double-booking**: `try_book` does a check-and-insert inside a `threading.Lock` — the in-memory analog of `INSERT ... ON CONFLICT DO NOTHING` on a unique `(teacher_id, start_at)`. **Dedup key: `(teacher_id, start_at)`.**
- Seed has 4 teachers across 4 timezones (Europe/Chisinau, America/New_York, Asia/Karachi, UTC) with varied weekly patterns.

## 5. Correctness — the hard parts, and how they're handled
- **DST**: local datetime built in the teacher's tz, then converted to UTC — wall-clock stays fixed, UTC offset shifts. Verified by a test crossing a DST boundary.
- **No partial slots**: a step is emitted only if `step_end <= rule_end` (a 09:00–09:40 rule yields 09:00 only).
- **Overlap, not just exact match**: a slot is excluded if `[start,end)` overlaps *any* booking interval.
- **Idempotency**: replaying the same booking is a no-op (200), never a second entry.
- **Slot integrity**: a booking/conflict response always returns the real slot — `start` = requested start normalized to UTC, `end` = `start + 30min`. A test asserts `end - start == 30min` on every booking response, so a zero-length or `now()`-style value fails. (Note: `/docs` schemas carry real examples; the earlier "start == end == now()" was Swagger's placeholder, not the API's output.)

## 6. Tests — 24 passing, 100% coverage on app code
`make test` runs `pytest -q --cov=app --cov-report=term-missing`.

```
app/controllers/repository.py   100%
app/controllers/scheduling.py   100%
app/routers/scheduling.py       100%
app/schemas/scheduling.py       100%
TOTAL                           100%   (24 passed)
```

Coverage by concern:

| Area | Tests |
|---|---|
| Slot math | happy-path sample, no-partial-slot, overlap exclusion, DST, empty availability |
| Booking | 201 booked, **booked slot is a real 30-min interval (not now()/zero-length)**, idempotent replay (one store entry), 409 + next_available, next_available exhausted, naive-tz interpretation, read/write agreement |
| Validation (422/reject) | unaligned start, outside availability, unknown teacher, rule end≤start, booking end≤start, booking spanning days, range too large, range to<from, invalid timezone |
| HTTP | free-slots 200, invalid-timezone 422, health |

## 7. Known limitation & production path
- **No `student_id` yet**: replay-vs-race is currently told apart by booking origin (seed = someone else → 409; runtime = own replay → 200). Real idempotency should key on caller identity — the documented next step, alongside swapping the in-memory store for Postgres + a unique constraint.
- Sensitive data (may involve minors): design keeps PII out of logs and minimizes what's stored; encrypt-at-rest / TLS / audit noted for the DB phase.

## 8. Run it
```bash
make install      # deps
make test         # 24 passing + coverage
make run          # http://localhost:8000/docs  (interactive Swagger)
```
```bash
curl -s localhost:8000/v1/scheduling/bookings \
  -H 'content-type: application/json' \
  -d '{"teacher_id":"t_001","start":"2026-07-06T09:30:00"}'
```
```
routers = thin HTTP · controllers = logic · schemas = Pydantic (validate at edge) · repository = state
```
Details: [architecture.md](architecture/architecture.md) · [prd.md](PRD/prd.md)
