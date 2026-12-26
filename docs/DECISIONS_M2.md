# DECISIONS.md: Milestone 2 entries (append to DECISIONS.md)

**2026-12-03. In-force status is computed from dates; `policy_status` is display-only.**
Why: POL-TXA-89582 reads "Active" but CLM-2024-2822 falls 3 days after its term ended. Discarded: trusting the label (that is the rule-table failure the client described).

**2026-12-03. The agent order is fixed in code; no LLM router.**
Why: the sequence File Reader → Coverage → Risk → Drafter never varies, and a router adds a failure mode and latency for no gain. Discarded: a manager agent with handoffs.

**2026-12-03. The drafter names the coverage line; code looks up the deductible and computes the payout.**
Why: which line responds is a reading of the clause wording (judgment), while the deductible and arithmetic are stored values (code). Discarded: the model returning an amount, and code choosing the line from `incident_type` (labels like "Hit and run" don't settle the line).
Update 2026-12-26: `code_coverage_line(claim)` (a keyword mapping over the loss type and narrative) is a **cross-check only**. It never picks the line: Coverage's line stands only when it equals the code mapping. A DENY for "line not carried" needs agreement; on disagreement or `none` the floor is ROUTE `coverage_review`, so the mapping can send a claim to a human but can never deny or approve on its own. The model still names the line, and code still looks up the deductible.

**2026-12-03. The deterministic fallback may only ROUTE to `manual_review`.**
Why: brief M3.5 requires fallback output to be distinguishable from model verdicts. A fallback that could APPROVE or DENY would be a rule table in disguise. Enforced in the `Recommendation` validator.

**2026-12-03. A refusal returns an identical 403 for not-entitled and not-found.**
Why: different codes let a caller enumerate claim IDs. Discarded: 404 for missing records.

**2026-12-03. Hybrid retrieval runs in Postgres (pgvector + tsvector) rather than OpenSearch.**
Why: a corpus of about 30 clauses doesn't justify about $100+/month and another service. Revisit above roughly 5k clauses.

**2026-12-03. The total-loss threshold is config, default 0.75 of ACV; client confirmation is outstanding.**
Why: it is a business parameter, not a model judgment. Discarded: hard-coding it, or letting the model decide total loss without a threshold fact.

**2026-12-03. Pricing is a fixed floor ($110k) plus an outcome bonus (up to $30k).**
Why: procurement gets a ceiling and the board gets a link to results. The floor alone sits below the revenue-per-engineer band, which is accepted as a land deal.

**2026-12-12. The door to the client systems is one MCP server.**
Why: every tool call passes one place where identity, per-user scope, idempotent writes and audit are enforced in code, which the model can't talk its way past. Any MCP-speaking agent can use the same tools without new wrappers. Discarded: agents calling the systems directly (access logic scattered, the LLM becomes the boundary) and a plain REST service (works, but every agent needs its own wrappers).

**2026-12-12. Models are OpenAI via the Agents SDK; Bedrock is the flip option.**
Why: the client's standard names an OpenAI key, and Bedrock model access is not enabled in the engagement account. Switching is one line (`LitellmModel`). Revisit when Bedrock access is granted.
