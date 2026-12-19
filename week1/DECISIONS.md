# DECISIONS.md

Engagement decision log. Newest first.

## 2026-12-12 · D-003 · The AI never decides a claim on its own
- **Decision:** every AI suggestion needs a licensed adjuster to confirm or change it.
- **Why:** the AI can make mistakes, and the brief requires a licensed adjuster to confirm every decision.
- **Alternatives considered:** let the AI approve simple claims automatically (rejected: one wrong approval costs real money and trust).
- **Owner:** FDE
- **Revisit when:** never for this pilot.

## 2026-12-12 · D-002 · Payout amounts are calculated in code
- **Decision:** the AI decides which coverage applies (for example, hail falls under comprehensive). Code calculates the amount: repair cost, or car value if totalled, minus that coverage's deductible.
- **Why:** money must be exact and auditable. The AI only picks the coverage; code does the maths.
- **Alternatives considered:** let the AI state the amount (rejected: can't be trusted for exact money).
- **Owner:** FDE
- **Revisit when:** the client adds payout rules that need reading policy wording.

## 2026-12-12 · D-001 · Policy dates are checked in code
- **Decision:** whether the policy was active on the incident date is worked out in code from the policy start and end dates.
- **Why:** dates come from the policy system, and comparing two dates is exact maths. The AI might misread them, and a stale "Active" label already fooled the old process on claim 2822.
- **Alternatives considered:** let the AI read the dates (rejected: can make mistakes on exact facts).
- **Owner:** FDE
- **Revisit when:** policies gain mid-term changes such as suspensions.
