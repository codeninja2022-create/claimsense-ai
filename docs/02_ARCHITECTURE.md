# Architecture

![ClaimSense architecture](architecture.svg)

Source: `scripts/draw_architecture.py` (regenerate with `python -m scripts.draw_architecture`). The numbered flows F1 to F26 are described in the key on the diagram.

## 1. The boundary, stated as a rule

> **Code decides who, when, how much, and whether an output is admissible. The model decides what the file means, and has to show where.**

Only two kinds of data cross the boundary (the red arrows):
- **In (F9, F13):** a *sealed dossier*, meaning code-computed facts marked read-only plus document text marked untrusted, and the clause hits retrieved for this run.
- **Out (F11, F16):** typed JSON only, as a tool call or a `DraftDecision`. Code validates it before anything uses it.

| Concern | Owner | Where | Why |
|---|---|---|---|
| Who is calling | **Code** | API + AuthN (Cognito JWT) | A prompt can't verify a signature |
| May they see this claim | **Code** | Authorisation AZ-01..05, before any read or agent | The brief requires this; a refusal must leak nothing |
| Is the policy in force on the loss date | **Code** | Dossier builder: `start ≤ incident ≤ end`, inclusive | Date arithmetic is exact. The `policy_status` label is stale on POL-TXA-89582 |
| Which lines are carried, deductibles, ACV | **Code** | Dossier builder, from the PAS record | These are stored values, so there is nothing to interpret |
| Repair/ACV ratio, total-loss threshold crossed | **Code** | Dossier builder (threshold is config, default 0.75) | Arithmetic |
| Prior claims in 12 months, sibling claims on the same VIN | **Code** | Dossier builder, from CMS history | The legacy `prior_claims_12mo` field disagrees with history on 5 of 20 claims |
| Documents expected vs present, OCR pending | **Code** | Dossier builder, from a lookup table | Deterministic completeness rule |
| Structured contradictions (e.g. a medical report on file while `injuries_reported=No`) | **Code** detects | Dossier builder | A field comparison. The model decides what the contradiction means |
| Does a clause respond, does an exclusion apply | **Model** | Coverage agent, citing retrieved `clause_id`s | Depends on the wording, which is why a rule table falls short |
| Is the narrative consistent across documents and history | **Model** | File Reader | Reading, not matching |
| Fraud, total-loss and injury exposure | **Model** | Risk Assessor | Judgment over the facts, not a score threshold |
| Outcome and reasoning | **Model** drafts | Decision Drafter | Synthesis of the above |
| Is the draft admissible | **Code** | Post-validator | Schema, grounding and constraint rules |
| Payout amount | **Code** | Payout calculator, after validation: `min(repair, ACV) − deductible[coverage_line]` | The model output has no money fields; it names the line, and code looks up the number |
| Final outcome | **Human** | Licensed adjuster (F21) | The co-pilot recommends and never decides |

## 2. Components

**Authorisation (AZ rules, code).** AZ-01: a valid token is required (else 401). AZ-02: an `adjuster` may access only claims where `assigned_adjuster == user_id`. AZ-03: a `senior_adjuster` may access any claim. AZ-04: `siu` may access only claims whose current recommendation is FLAG. AZ-05: confirm/override requires `licensed=true` and AZ-02 or AZ-03. A denial writes an audit event (F3), returns the identical 403 body (F4), and no agent runs.

**Dossier builder (code).** Calls only typed, claim-scoped boundary routes (F7) and produces `ComputedFacts` (`contracts/decision.py`). `scripts/validate_fixtures.py` computes the same facts over the fixtures today, so the logic is testable before the agents exist.

**Agents (model).** There are four, run in a fixed order by the orchestrator. That order is code, not an LLM router, because the sequence never varies and a router would add a failure mode for nothing. Each agent uses `output_type` with strict JSON schema. Only the Coverage agent has a tool, `search_clauses`, and its wrapper binds `claim_id`, `policy_form` and `as_of` in code, so the agent can't search another policy form or date. No agent has a write tool.

**Post-validator (code).** It rejects a `DraftDecision` when any of these hold:
- V1: the schema is invalid.
- V2: a cited `clause_id` is not in this run's `retrieved_ids`.
- V3: a quote is not a verbatim substring of its source.
- V4: a cited `document_id` is not in the claim's manifest.
- R1: APPROVE while `in_force_on_incident_date=false`.
- R2: APPROVE without a `coverage_line`, or with a `coverage_line` (collision or comprehensive) the policy does not carry. The model picks the line from the clause wording; code checks it is carried and uses it to look up the deductible.
- R3: the output mentions a claim or policy ID other than this claim's or its siblings'.

On a rejection the drafter gets one retry, with the violation named. A second failure triggers the **deterministic fallback**: ROUTE to `manual_review`, tagged `deterministic_fallback`, with no model judgments attached. The fallback never emits APPROVE or DENY, so its output can't pass for a model decision (brief M3.5).

**Outcome precedence (applied by the drafter, checked by the validator).** DENY (the policy does not respond) comes before FLAG (refer to SIU), which comes before ROUTE (a specialist desk is needed), which comes before APPROVE.

**Data-access boundary (code).** This is the only component holding client-system credentials. Routes are claim-scoped (`/cms/claims/{id}/…`, `/pas/claims/{id}/policy`), so a client can't fetch an arbitrary policy or document by ID. It enforces the idempotency rules (`docs/05_CONTRACTS.md`).

## 3. Runtime on AWS

| Concern | Choice | Alternative discarded and why |
|---|---|---|
| Compute | ECS Fargate, two services (api, boundary) | Lambda: the 4-agent run approaches timeout and cold starts hurt p95. EKS: too much to operate for a 5-week pilot |
| Identity | Cognito user pool with `custom:licensed` and groups as roles | Rolling our own JWT: not worth the risk |
| Systems of record (synthetic) | RDS Postgres 16 with pgvector; S3 for document text | OpenSearch: about $100+/month for 30 clauses. Hybrid BM25 + vector in Postgres is sufficient |
| Audit | DynamoDB, append-only (IAM denies Update and Delete), PITR on | CloudWatch only: not queryable per user and resource |
| Idempotency store | DynamoDB conditional put, 30-day TTL | Redis: one more service to run |
| Observability | CloudWatch logs, metrics and dashboard; alarm on 5xx rate > 2% over 5 min → SNS | Third-party APM: an extra data processor |
| Secrets | Secrets Manager, injected at task start | Env files: leak risk |
| CI/CD | GitHub Actions with OIDC to AWS. Eval gate before `docker push` to ECR | Long-lived AWS keys in CI |

## 4. Latency budget (target p95 ≤ 90 s)
Authorisation plus dossier reads take about 1.5 s. File Reader about 15 s, Coverage including 1–2 tool calls about 20 s, Risk about 12 s, Drafter about 15 s. Validation and payout take under 0.2 s. A single drafter retry adds about 15 s. The total is about 63 s nominal and about 78 s with a retry. Per-agent timeouts are 30 s, and an agent that times out falls back to ROUTE (`manual_review`).
