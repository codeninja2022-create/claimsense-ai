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
| Who is calling | **Code** | API + AuthN (Cognito JWT), passed on behalf of the user to the MCP server | A prompt can't verify a signature |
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

**The MCP server: the one governed door (code).** Agents never open a connection to a client system. Every read and write goes through one participant-owned MCP server, the only component holding client-system credentials. It enforces, in code and on every call:
- **who is asking:** the user's identity comes from the verified token and is passed on behalf of that user, never a standing super-user;
- **what they may see:** per-user scope (AZ rules). An unknown ID and a forbidden ID get the same refusal, so IDs can't be probed;
- **safe retries:** writes need an `Idempotency-Key`, so the same request twice changes nothing twice;
- **a record of everything:** one append-only audit row per call, allowed or denied.

| MCP tool | Kind | Called by | Notes |
|---|---|---|---|
| `get_claim` | read | dossier builder (code) | claim-scoped |
| `get_claim_history` | read | dossier builder (code) | minimal fields, no narrative or names |
| `get_policy_for_claim` | read | dossier builder (code) | the policy is reached through the claim, never by bare ID |
| `list_documents`, `get_document_text` | read | dossier builder (code) | text marked untrusted |
| `search_clauses` | read | **Coverage agent** (its only tool) | form, date and claim bound in code |
| `submit_recommendation` | write | post-validator path (code) | never exposed to an agent |
| `record_adjuster_decision` | write | API, on the adjuster's click | licensed + entitled user only |
| `request_documents` | write | post-validator path (code) | draft only; adjuster releases it |

**Defense in depth.** Scope is enforced in the MCP server and again by row-level checks in the systems' data layer. The agent's instructions mention scope too, but that is advisory, never the boundary.

## 3. Choices the client will ask about

### 3.1 Stack-choice matrix (scored for this client)
Weights: platform fit 0.30, identity 0.20, compliance 0.20, cost 0.10, ecosystem 0.10, isolation 0.10. Scores 1–5.

| Stack | Platform fit | Identity | Compliance | Cost | Ecosystem | Isolation | **Weighted** |
|---|---|---|---|---|---|---|---|
| **Agents SDK + OpenAI models, hosted on AWS (chosen)** | 5 | 4 | 4 | 4 | 5 | 3 | **4.30** |
| Agents SDK + Claude on AWS Bedrock | 3 | 4 | 5 | 4 | 5 | 5 | 4.10 |
| Agents SDK + Azure AI Foundry | 2 | 5 | 5 | 3 | 5 | 4 | 3.80 |
| Google ADK + Gemini on GCP | 2 | 3 | 4 | 5 | 4 | 3 | 3.20 |

**Why it lands here:** the client's technology standard names the OpenAI Agents SDK with an OpenAI API key, hosted on AWS, and Bedrock model access is not enabled in the engagement account, so Bedrock's platform fit is 3 today. **When it flips:** once Bedrock model access is granted, Bedrock scores 4.40 and wins on isolation (models run inside the client's AWS account). Switching costs one line, because the harness is the same SDK (`LitellmModel("bedrock/…")`). Stack follows the client, not preference.

### 3.2 Integration topology
Three systems, request/reply, five weeks to ship: **point-to-point, funnelled through the one MCP server.** That keeps a single governed door (scope + audit) inside a simple topology. Not an integration hub (iPaaS), because three systems don't justify its cost and lock-in. Not an event mesh, because nothing needs real-time push. **Revisit when** claim intake becomes event-driven (claims arriving as a stream) or the account grows past about five source systems.

### 3.3 Model routing and cost per claim
Cheap model for volume reading, smart model only where the outcome (and so money) is decided. Model names are config (`MODEL_SMALL`, `MODEL_LARGE`), chosen against the current OpenAI price list at build time.

| Agent | Model tier | Why | Est. tokens per claim (in / out) |
|---|---|---|---|
| File Reader | small | reads a lot, extracts and compares | ~8k / 1k |
| Coverage | **large** | interprets clause wording: decides whether the policy responds | ~6k / 1k |
| Risk Assessor | small | structured judgment over facts the dossier already lists | ~4k / 0.7k |
| Decision Drafter | **large** | final synthesis; the outcome an adjuster acts on | ~5k / 1k |

**Cost per claim** = Σ(tokens × price per tier), about 23k input / 3.7k output in total. It is reported as "$X per claim at Y claims a month", a sentence a CFO can sign, and measured on every eval run in M5. Levers: cache the policy-clause context (it repeats on every claim), run eval batches at batch pricing, and cap turns per agent so one bad loop can't burn a day's budget.

### 3.4 Where it runs: Fargate now, AgentCore when it outgrows it

| | Lambda | ECS Fargate (chosen) | Bedrock AgentCore Runtime |
|---|---|---|---|
| Session length | 15 min cap | no cap | hours |
| Fits our shape | agents yes; the always-on MCP server and API less well | API + MCP server + agents as containers, one compose file locally | managed sessions, identity, memory, tracing |
| Cost at pilot scale | ~free | a few dollars a month (small tasks) | consumption-based |

**Chosen: ECS Fargate**, because the brief asks for containers that start with one command, and the MCP server is a long-running service. **Graduate to AgentCore Runtime** (and AgentCore Gateway/Identity for the door and on-behalf-of identity) when procurement asks for per-session isolation and managed identity, or sessions outgrow minutes. It hosts the same Agents SDK code unchanged.

## 4. Runtime on AWS

| Concern | Choice | Alternative discarded and why |
|---|---|---|
| Compute | ECS Fargate, two services (api, mcp-server) | Lambda: the 4-agent run approaches timeout and cold starts hurt p95. EKS: too much to operate for a 5-week pilot |
| Identity | Cognito user pool with `custom:licensed` and groups as roles | Rolling our own JWT: not worth the risk |
| Systems of record (synthetic) | RDS Postgres 16 with pgvector; S3 for document text | OpenSearch: about $100+/month for 30 clauses. Hybrid BM25 + vector in Postgres is sufficient |
| Audit | DynamoDB, append-only (IAM denies Update and Delete), PITR on | CloudWatch only: not queryable per user and resource |
| Idempotency store | DynamoDB conditional put, 30-day TTL | Redis: one more service to run |
| Observability | CloudWatch logs, metrics and dashboard; alarm on 5xx rate > 2% over 5 min → SNS | Third-party APM: an extra data processor |
| Secrets | Secrets Manager, injected at task start | Env files: leak risk |
| CI/CD | GitHub Actions with OIDC to AWS. Eval gate before `docker push` to ECR | Long-lived AWS keys in CI |

## 5. Latency budget (target p95 ≤ 90 s)
Authorisation plus dossier reads take about 1.5 s. File Reader about 15 s, Coverage including 1–2 tool calls about 20 s, Risk about 12 s, Drafter about 15 s. Validation and payout take under 0.2 s. A single drafter retry adds about 15 s. The total is about 63 s nominal and about 78 s with a retry. Per-agent timeouts are 30 s, and an agent that times out falls back to ROUTE (`manual_review`).
