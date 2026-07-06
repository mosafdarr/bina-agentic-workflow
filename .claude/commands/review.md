# /review

Review the code just written this session. Be honest - "all good" is useless. This is a critical self-review.

Output EXACTLY this skeleton. Under 22 lines. Plain words.

## Tests
<ran them? pass or fail. if fail, that is finding 1>

## Findings (worst first)
1. <file:line> - <why it matters in production> -> <one-line fix>
(2-4 real findings: race conditions, swallowed errors, N+1 queries, missing input validation, hardcoded config)

## Prod gaps
- <what is missing for production: a metric/log/trace, config/secrets, security> (max 4)

## Done well
- <the single strongest decision - so it is not all criticism>

Rules:
- Order: correctness > data loss > security > performance > style. Never lead with style.
- Be specific: name the actual function or line. Generic advice is worthless.
- If the code is genuinely clean, critique the weakest design decision instead.
- If tests fail, that is finding 1. Say it plainly, give the fix.
