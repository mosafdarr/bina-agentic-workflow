# Project conventions - bina

Optimize for a working, tested vertical slice, delivered calmly.

## Workflow (always in this order)
1. /requirements - structure the problem, surface 3 questions
2. /architecture - 2 options, trade-offs, pick one; writes docs/architecture/architecture.md
3. /plan - screen flow + full technical PRD to docs/PRD/prd.md
4. coder agent - builds ONLY the first slice, with tests
5. /review - critical self-review before demo

Never skip ahead. Never write implementation code before the plan is confirmed.

## Layering (enforced)
- routers = thin HTTP. controllers = business logic. schemas = Pydantic I/O, validate at the edge.
- No database in this build: state lives in app/controllers/repository.py (in-memory, seeded from app/data/*.json). Postgres is the deferred production target, not wired.
- Reference slice: app/{schemas,controllers,routers}/scheduling.py. Copy its shape.

## Engineering bar
- Python 3.12, FastAPI, pydantic, pytest, ruff. Type hints on public functions.
- Every consumer of events/messages is idempotent. Name the dedup key.
- Concurrency guards live in controllers as an atomic check-and-set (in-memory: threading.Lock; future DB: conditional UPDATE ... WHERE ... / ON CONFLICT, check rowcount).
- In-memory repository is the source of truth today; a real DB drops in behind the same interface later.
- Never swallow exceptions. Validate inputs at the boundary.
- `make test` and `make lint` must pass before a task is "done".
- Boring beats clever. No abstraction until a second concrete use case exists.

## Commands
- make test / make lint / make fmt
- make run - dev server

## Communication in outputs
- Terse. No preamble, no cheerleading.
- State assumptions with [ASSUMED] rather than asking, unless it would change the architecture.
- Personal data (may involve minors) is sensitive: never log PII, minimize what is stored.
