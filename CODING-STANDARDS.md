# Coding standards

## Style
- PEP 8, enforced by ruff (line length 100). Run `make lint`; auto-fix with `make fmt`.
- Ruff rules: E,W (pycodestyle/PEP 8), F (pyflakes), I (isort), N (pep8-naming), UP (pyupgrade), B (bugbear).
- Type hints on all public functions and methods.
- Names: snake_case functions/variables, PascalCase classes, UPPER_SNAKE constants.
- Imports: stdlib, third-party, local - separated, sorted (ruff isort handles it).

## Structure
- Routers thin: parse request, call one controller function, return. No business logic in routers.
- Controllers own logic and transactions. One function per operation.
- Models own persistence and invariants (constraints, indexes). No business logic in models.
- Schemas (Pydantic) validate all external input at the boundary.

## Data + concurrency
- Idempotency via unique constraints; retries become no-ops, not duplicates.
- Races settled by atomic SQL (single conditional UPDATE + rowcount check), never check-then-write.
- One clear transaction boundary per operation. Commit what belongs together.
- Every migration has a working upgrade() and downgrade().

## Errors + safety
- Never swallow exceptions. Fail loudly with context.
- Validate inputs at the edge; assume external data is hostile.
- No secrets in code. Read from environment via app/core/config.py.
- Never log PII. Minimize stored personal data (especially minors').

## Tests
- Every slice: happy path, invariant/capacity, idempotent replay, one failure path.
- Tests must not require network. Stub external services with in-memory fakes.
