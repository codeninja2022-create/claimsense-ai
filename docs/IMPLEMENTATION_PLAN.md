# ClaimSense AI — Implementation and Learning Plan

## 1. Objective

Complete my existing ClaimSense AI project as a production-grade insurance claims adjudication co-pilot that satisfies all five official capstone milestones.

Repository: https://github.com/codeninja2022-create/claimsense-ai

My goal is not simply to generate a working application. I want to understand its business workflow, architecture, implementation, security, evaluations and production operations so I can confidently discuss them in Staff/Principal AI Engineer interviews.

Use the official capstone brief and grading rubric as the source of truth.

## 2. How you must work with me

Act as an engineering mentor and implementation partner, not just a code generator.

- Implement one small, independently testable capability at a time.
- Before coding, explain the business purpose using a concrete claim example.
- Explain the input, output, execution flow, component responsibilities and design decisions.
- Show the files you intend to create or modify and why.
- Wait for my approval before implementing each submodule.
- Avoid excessive file creation, unnecessary abstractions and overengineering.
- After implementation, walk me through one actual request across the relevant files and functions.
- Provide commands I can execute myself.
- Include positive, negative, edge-case and failure tests.
- Report actual test results and limitations.
- Ask me a few questions to verify my understanding.
- Stop after each submodule until I approve the next step.

Maintain CLAUDE.md, IMPLEMENTATION_ROADMAP.md, CAPSTONE_CHECKLIST.md and DECISIONS.md so that future sessions retain these instructions, progress and architectural decisions.

## 3. Review the existing repository

Do not rebuild functionality unnecessarily.

Inspect existing contracts, schemas, CSV fixtures, validation scripts, tests, evaluation cases and milestone documentation.

The previous repository review identified:

- 20 synthetic claims.
- 15 policies.
- 74 document metadata records.
- Existing Pydantic contracts and JSON schemas.
- CSV parsing and validation code.
- Initial 20 evaluation cases.
- In-memory idempotency implementation.
- Milestone 1 and 2 design artifacts.

Verify the current state rather than assuming these findings are still complete.

### Review data and schema before implementing

Preserve the original supplied CSV datasets and intentional inconsistencies.

Specifically review:

- Whether actual PostgreSQL ingestion already exists.
- Primary keys, foreign keys and data types.
- Claim, policy, vehicle, document and adjuster relationships.
- Missing policy-form and version mapping connecting policies to RAG clauses.
- Synthetic document content, which is separate from document metadata.
- Policy cancellation, effective dates, coverage, deductibles and limits.
- Mapping Entra ID users to assigned adjusters.
- Data requirements for all four agents, human approval and evaluations.
- Durable idempotency and concurrency requirements.

Use supplementary datasets instead of modifying original fixtures unnecessarily.

Present the proposed schema and ER diagram for approval before implementing migrations or changing existing data.

## 4. Technology stack

- Frontend: React, TypeScript, Vite and Tailwind CSS.
- Backend: Python and FastAPI.
- Agent framework: OpenAI Agents SDK.
- Models: Configurable OpenAI models, with AWS Bedrock as an evaluated alternative.
- Database: PostgreSQL with pgvector and full-text search.
- Document storage: AWS S3, with a local development equivalent.
- Integration: Custom governed MCP server.
- Authentication: Microsoft Entra ID, JWT and OAuth On-Behalf-Of.
- Authorization: RBAC and claim-assignment-based resource authorization.
- Local execution: Docker Compose.
- Cloud deployment: AWS ECS Fargate.
- Observability: OpenTelemetry and CloudWatch.
- CI/CD: GitHub Actions.
- Evaluations: Python evaluation harness and complementary Promptfoo checks.

Preserve existing working technology choices unless there is a justified reason to change them.

Use synthetic data only.

## 5. Implementation roadmap

### Module 1 — Database, ingestion and Claims Dashboard

Implement incrementally:

1. Review the data model and finalize the relational schema.
2. Implement database migrations.
3. Load synthetic CSV records into PostgreSQL.
4. Verify relationships and duplicate-safe ingestion.
5. Implement FastAPI endpoints for assigned claims and claim details.
6. Build a basic Claims Dashboard and Claim Details UI.

The dashboard must display existing claims assigned to the selected development user.

Use local synthetic identities until real authentication is implemented. Do not expose unsecured intermediate functionality publicly.

Learning goal: trace a claim from CSV to database, API and UI.

### Module 2 — Deterministic Dossier Builder

Build a reusable non-LLM component to retrieve and aggregate claim records, policy details, claim history and supporting documents.

Compute policy validity, purchased coverage, deductibles, repair-to-value ratio, missing documents and structured contradictions.

Reuse existing calculations and ComputedFacts contracts.

Learning goal: independently generate and inspect a complete dossier without invoking an LLM.

### Module 3 — Policy RAG

Create synthetic policy wording, coverage clauses, conditions and exclusions.

Implement extraction, chunking, embeddings, full-text search, vector search, hybrid ranking and source attribution.

Filter retrieval by the claim's actual policy form, edition and effective date. Bind these filters in deterministic code.

Keep policy corpus ingestion separate from runtime retrieval.

Learning goal: inspect which policy clauses are retrieved, why they are relevant and how retrieval quality is measured.

### Module 4 — Four individual agents

Implement and test each independently using OpenAI Agents SDK and strict typed outputs:

- File Reader: interpret documents and identify inconsistencies.
- Coverage Agent: use RAG to determine applicable coverage and exclusions.
- Risk Agent: assess fraud, injury and total-loss exposure.
- Decision Drafter: synthesize findings and recommend APPROVE, DENY, FLAG or ROUTE.

Each judgment must cite supporting evidence.

Learning goal: understand each agent's prompt, inputs, tools, outputs and responsibility.

### Module 5 — Orchestration and guardrails

Connect the four agents in a fixed sequential workflow.

Implement:

- Shared typed workflow state and persistent checkpoints.
- Input and output guardrails.
- Deterministic business-rule validation.
- Citation verification.
- Payout calculation using Decimal arithmetic.
- Timeouts, bounded retries and execution budgets.
- Safe fallback to manual review.
- Explicit distinction between model judgment, deterministic facts and fallback output.

No agent may perform a final claim decision or directly execute a write.

Learning goal: trace an entire claim through the pipeline and demonstrate safe failure handling.

### Module 6 — MCP integration

Implement a custom governed MCP server exposing tools for:

- Claims Management System.
- Policy Administration System.
- Document Store.

Reuse existing typed contracts.

Ensure agents access downstream systems only through the controlled boundary. Dossier Builder may invoke MCP tools programmatically without an LLM.

Learning goal: independently test MCP tool discovery, invocation, typed responses and error handling.

### Module 7 — Authentication and authorization

Implement:

- Real Entra ID test users.
- JWT validation.
- Application roles and resource-level permissions.
- Claim assignment mapped to verified user identity.
- Real OAuth OBO token exchange for downstream API calls.
- Authorization before agent invocation.
- Independent MCP authorization on every tool call.
- Database-level protection where appropriate.
- Audit records for every allowed and denied access.

Use the existing capstone assignment model. Claim-type restrictions are optional, not mandatory.

Demonstrate two users with the same role requesting the same claim: one receives 200 and the other 403.

Verify that denied requests return no claim data and invoke no agent.

Learning goal: trace identity and authorization across every trust boundary.

### Module 8 — Human approval and write-back

Implement:

- Recommendation persistence and review queue.
- Confirm and override actions.
- Licensed-adjuster authorization.
- Durable idempotency and optimistic concurrency.
- Immutable decision history.
- Audit logging.

Only an authorized human confirmation can change the final claim status.

Learning goal: demonstrate approval, override, duplicate requests and interrupted workflow recovery.

### Module 9 — Offline evaluations and CI gates

Expand the existing evaluation dataset from 20 to 150 cases.

Include:

- All four recommendation outcomes.
- Retrieval and citation correctness.
- Fraud recall and precision.
- Missing and contradictory evidence.
- Prompt injection.
- Cross-record leakage.
- Forced automatic decisions without human approval.

Use deterministic assertions, execution-based grading and calibrated LLM-as-judge where appropriate.

Add Promptfoo as a complementary evaluation harness.

Implement fast mock tests and a full real-model release evaluation gate. A failed required gate must block image publication or deployment.

Version the dataset, prompts, models, code and evaluation results.

Learning goal: understand how evaluation cases are constructed, executed, graded and used as release gates.

### Module 10 — Tracing, metrics and dashboards

Implement basic telemetry from the first module, then expand it across the complete workflow.

Trace API requests, authorization, MCP calls, dossier creation, RAG, agent calls, validation and persistence.

Explain how spans and application events become aggregated metrics.

Implement dashboards covering:

- Request volume and error rate.
- p95 latency.
- Agent and tool failures.
- Token usage and cost per claim.
- Guardrail violations and fallback rate.
- Evaluation quality.

Include at least one configured operational alarm. Keep audit logging independent of sampled traces.

Learning goal: select a specific request and identify where a failure or latency issue occurred.

### Module 11 — Online evaluations and drift detection

Implement a separately testable asynchronous pipeline:

Agent output → evaluation queue → evaluator → result store → metric aggregation → dashboard → alert.

Explain and implement:

- Sampling and critical safety checks.
- Evaluation event schema and trace correlation.
- Deterministic and semantic grading.
- Time-window aggregation.
- Quality baselines and minimum sample sizes.
- Drift thresholds and alerting.
- Investigation using traces and evaluation results.

Online evaluations must evaluate actual execution outputs rather than simply replaying the offline golden dataset.

Demonstrate simulated production traffic, a deliberate quality regression, an alert and investigation of the failing component.

Learning goal: understand precisely how production quality is measured and monitored.

### Module 12 — AWS deployment and reliability

Implement repeatable deployment with Docker, ECS Fargate, secure IAM, secret management and persistent storage.

Include:

- Single-command local startup.
- CI/CD deployment workflow.
- Model routing and cost controls.
- Performance and load testing.
- Operational SLI/SLO definitions.
- Incident detection, rollback and verified recovery.

Preserve the existing agreed business targets unless I explicitly approve changes.

Learning goal: understand deployment, failure recovery, operational costs and performance.

### Module 13 — Final evidence and handover

Complete and verify all official capstone requirements:

- Engagement charter and stakeholder RACI.
- Quantified success criteria.
- SoW, architecture, pricing and risk register.
- Dated architectural decisions.
- Integration contracts and synthetic data shapes.
- Working four-agent application.
- Final tagged GitHub commit.
- Reachable deployed frontend.
- 150-case real-model evaluation report.
- Two-user authorization evidence.
- Dashboard and alarm evidence.
- Successful CI run.
- Incident drill and one-page incident report.
- Runbook covering adding users, rollback, manual escalation and policy corpus updates.
- Observation document and consolidated handover pack.
- Annotated deployment screenshots.
- Client demonstration recording under ten minutes.

Compare measured system performance against the agreed business baseline. Never fabricate results.

Prioritize mandatory capstone requirements before optional enhancements.

## 6. Definition of done for every submodule

A module is complete only when:

- The implementation works.
- Appropriate tests pass.
- I have reproducible demonstration commands.
- The important execution path is explained.
- Design decisions and limitations are documented.
- Evidence is captured.
- The capstone checklist is updated.
- I confirm my understanding before we proceed.

## 7. Start here

For your first response, perform a repository assessment and present ONLY Module 1's design.

Show:

1. Existing implementation and identified gaps.
2. Existing versus proposed data schema.
3. ER diagram and sample records.
4. Required additions to the existing datasets.
5. Policy-to-clause relationships.
6. Claim-to-adjuster identity relationships.
7. Document storage design.
8. Ingestion, API and UI data flow.
9. Proposed files to create or modify.
10. Small implementation steps and acceptance tests.

Keep your explanation concise and use concrete examples.

Do not write implementation code until I approve the design. Do not implement future modules yet.