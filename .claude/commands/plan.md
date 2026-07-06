# /plan

The requirements and chosen architecture are in context (also in docs/architecture/architecture.md). Produce the plan.

Do TWO things:
1. Print the SCREEN version - dead simple, so I understand the flow at a glance and never get confused.
2. Write a FULL TECHNICAL PRD to docs/PRD/prd.md (create the folder if missing). This is real implementation documentation an engineer builds from - NOT the same as the screen version. It must name concrete models, controllers, routers, endpoints, and migrations, matching this repo's structure (app/models, app/controllers, app/routers, app/schemas, alembic/versions).

============================================================
## SCREEN VERSION - print exactly this. Plain words only. Explain like I am smart but tired.
============================================================

## What we build
<one plain sentence, no jargon>

## How it works (the flow)
1. <plain step - what happens first>
2. <plain step - what happens next>
3. <plain step>
4. <plain step>
(max 5 steps. Each step ONE short line. Everyday words.)

## Build first today
<the ONE piece I code first, in plain words>
Test: <the one test that proves it works> (+ send the same event twice, get one result)

## Later
- <piece we skip for now>
- <piece we skip for now>

## Questions for you
- <thing I need answered> (max 3)

============================================================
## FILE docs/PRD/prd.md - FULL TECHNICAL SPEC. Detailed. This is the implementation blueprint.
============================================================

# Technical PRD: <system name>

## 1. Overview
<3-4 sentences: what the system does, who calls it, where it sits.>

## 2. Scope
- In scope: <bullets>
- Out of scope: <bullets>
- The vertical slice built first: <one path, end to end>

## 3. Architecture summary
<2-3 sentences pointing to docs/architecture/architecture.md, plus the sync-vs-async split.>

## 4. Data model
For each table:
### <table_name>  (app/models/<file>.py)
- Columns: name : type : notes (PK, FK, default)
- Indexes: <columns and why>
- Constraints: <unique / check constraints, especially any used for idempotency or invariants>
- Alembic migration: alembic/versions/<slug>.py (upgrade + downgrade summary)

## 5. Schemas (app/schemas/<file>.py)
For each request/response Pydantic model:
- <ModelName>: fields : types : validation rules

## 6. Controllers (app/controllers/<file>.py)
For each business operation - one function:
- <function(signature) -> ReturnType>
- What it does, step by step (numbered)
- Concurrency / idempotency handling (name the exact SQL guard, e.g. conditional UPDATE ... WHERE seats_taken < cap, check rowcount)
- Failure handling (what it does on each failure branch)
- Transaction boundary (what commits together)

## 7. Routers (app/routers/<file>.py)
For each endpoint:
- METHOD /path -> controller function
- Request schema -> Response schema
- Status codes
- Notes: idempotency-key header if relevant, auth, rate limits

## 8. Events (if event-driven)
For each event:
- Name (past tense, e.g. ClassCancelled)
- Producer -> Consumer(s)
- Payload fields
- Partition/dedup key
- Delivery semantics (at-least-once + idempotent consumer; name the dedup key)

## 9. Migrations plan
- Ordered list of alembic revisions to create, each: revision message + what it creates.
- Command: alembic revision --autogenerate -m "..."  then  alembic upgrade head

## 10. Test plan
- Unit: happy path, capacity/invariant, idempotent replay (same input twice = one effect), one failure path.
- Where: tests/test_<slice>.py
- Command: pytest -q

## 11. Build order
1. First slice: <smallest end-to-end path> + tests
2. Then: <next>
3. Later: <deferred>

## 12. Open questions
- <unknown> (max 3)

## 13. Production notes
- Observability: which logs/metrics/traces and where.
- Security (minors' data if relevant): encrypt at rest (KMS), TLS, least privilege, audit reads, never log PII, no custom crypto.
- Scaling: the first thing that becomes the bottleneck and how to scale it (stateless services + more workers, partition by key, pgbouncer for connections).

Rules:
- The FILE version is genuinely technical and specific - real table names, real function signatures, real endpoints, real migration steps. No vague filler.
- The SCREEN version stays plain and short - only: what we build, how it works, build first, later, questions.
- The first build slice is ONE path, end to end, with a test. Everything else stubbed.
- Follow this repo's layering: routers thin, controllers hold logic, models + schemas separate, migrations via Alembic.
- Enforce PEP 8 / the repo's ruff rules in any code the PRD implies.
