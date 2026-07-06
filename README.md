# bina

FastAPI teacher-availability & booking service. No database: state lives in an in-memory repository seeded from `app/data/teachers.json`.

## One-time setup
```bash
python -m venv .venv && source .venv/bin/activate
make install                 # deps
make test                    # should pass
make run                     # http://localhost:8000/docs
```

## Workflow
1. `/requirements`  -> structure the problem, ask 3 questions
2. `/architecture`  -> pick a design; writes docs/architecture/architecture.md
3. `/plan`          -> plain screen flow + full technical PRD to docs/PRD/prd.md
4. coder agent      -> builds the first slice with tests
5. `/review`        -> critical self-review

## Layout
```
app/
  main.py                  entry point
  schemas/scheduling.py    Pydantic request/response (validate at the edge)
  controllers/
    scheduling.py          business logic (slot math + booking guard)
    repository.py          in-memory store, seeded from data/teachers.json
  routers/scheduling.py    thin HTTP endpoints (/v1)
  data/teachers.json       seed data
tests/                     pytest
docs/architecture/         architecture.md (written by /architecture)
docs/PRD/                  prd.md (written by /plan)
```

Reference slice: `app/{schemas,controllers,routers}/scheduling.py`. Copy its shape.

## Scheduling service
Computes bookable 30-min slots from a teacher's weekly availability minus existing
bookings, and books a slot without double-booking.

Two endpoints (prefix `/v1/scheduling`):
- `POST /free-slots` — `{teacher_id, timezone, availability, bookings, query_range}` -> free slots (UTC).
- `POST /bookings` — `{teacher_id, start}` -> 201 booked / 200 already_booked / 409 conflict+next_available / 422 not bookable.

```bash
make run   # then:
curl -s localhost:8000/v1/scheduling/bookings \
  -H 'content-type: application/json' \
  -d '{"teacher_id":"t_001","start":"2026-06-01T09:30:00"}'
make test  # pytest with --cov=app --cov-report=term-missing
```

Design decision: compute-on-read (slots derived per request, never stored), all
time math in UTC (DST-correct), and booking guarded by an atomic check-and-set under
a `threading.Lock` — the in-memory analog of INSERT ... ON CONFLICT DO NOTHING on a
unique `(teacher_id, start_at)`. Postgres is the deferred production target.

## Make targets
`make install | test | lint | fmt | run`
