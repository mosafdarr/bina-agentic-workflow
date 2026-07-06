# /architecture

The requirements are in context. Design the system. Keep it simple - pick the smallest thing that works.

Do TWO things:
1. Print the SCREEN version below - keep it tiny and scannable.
2. Write the FULL version to docs/architecture/architecture.md (create the folder if missing).

============================================================
## SCREEN VERSION - print exactly this. Under 18 lines. Telegraphic. No markdown tables.
============================================================

## In one line
<the whole design as ONE sentence I can say out loud>

## Options
A. <name> - <3 to 5 words, incl. build cost>   <- simplest, pick unless a number forbids
B. <name> - <3 to 5 words>

## Pick: <A or B>
<one reason, one line, tied to a number>
Risk: <risk> -> <fix>

## Diagram
<ascii, max 6 lines, boxes and arrows only>

## What breaks
- Same event twice -> dedup on <exact key>
- Worker down -> <backlog / replay in 4-5 words>
- Race on last seat/row -> <DB guard in 4-5 words>

============================================================
## FILE docs/architecture/architecture.md - the full detail.
============================================================

# Architecture: <system name>

## Background
- What this system is for (2 lines)
- Constraints that shaped it (max 3 bullets)
- Assumptions from requirements (max 3 bullets)

## Options + trade-offs
A. <name>: <one line>
B. <name>: <one line>

| | A | B |
|---|---|---|
| Complexity | | |
| Scales to | | |
| Speed to build | | |

## Pick
<A or B> because <reason>. Risk: <risk> -> <fix>.

## Diagram
<the same ascii diagram>

## What breaks and how I handle it
- Same event twice -> dedup on <key>
- Worker down for an hour -> <backlog / DLQ / replay>
- Race on one row -> <conditional update>
- <domain-specific failure, e.g. no match -> queue for admin>

## Delivery + data
- At-least-once + idempotent consumers. Dedup key: <key>.
- Postgres is source of truth. Cache is disposable.
- If minors' data: encrypt at rest (managed KMS), TLS, least privilege, audit reads, no custom crypto.

Rules:
- Option A is always the simplest design that meets the numbers.
- The SCREEN version has NO tables and NO PII/delivery sections - those live only in the file.
- Fold build-cost and complexity into the option line on screen.
