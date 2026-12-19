# Statement of Work: ClaimSense AI claims adjudication co-pilot (pilot)

**Parties:** the forward-deployed engineer building ClaimSense ("Vendor") and one Texas motor insurer ("Client"). **Term:** five engagement weeks from signature. **Version:** 1.0, Week 2.

## 1. Purpose
Adjusters work every claim by hand across three systems, with inconsistent and unrecorded reasoning. Vendor will build a co-pilot that returns a draft first decision for one claim within minutes, with its reasoning and cited evidence, for a licensed adjuster to confirm or override.

## 2. Scope
**In scope.**

1. One Vendor-owned **MCP server**, the single governed door to the Client's three systems (claims, policy and wording, documents). It enforces authentication, per-user scope, idempotent writes and audit; agents never reach a system directly (`docs/05_CONTRACTS.md`).
2. A deterministic spine in code covering identity, entitlement, policy-term dates, coverage carried, deductibles, ACV ratios, claim history, document completeness and payout arithmetic.
3. Four agents on the OpenAI Agents SDK with strict typed output: File Reader, Coverage (citing retrieved clauses), Risk Assessor and Decision Drafter. The four outcomes are APPROVE, FLAG, ROUTE and DENY.
4. Idempotent writes for draft recommendations and adjuster confirm/override (CMS), and draft document requests (DMS, optional).
5. An audit record for every call, an adjuster web UI, containers on AWS, and CI whose evaluation gate blocks the image push.
6. A 150-case evaluation suite (with injection, leakage and forced-auto-decision families), a dashboard with an alarm, an incident drill, a runbook and a handover pack.

**Out of scope:** payments, claimant contact, decisions without an adjuster, real data, changes to systems of record, subrogation, salvage, reserving and injury valuation.

## 3. Acceptance criteria
Tested at handover on held-out claims, by a first-time user working from the deployed system and its docs.

| # | Criterion | Threshold |
|----|----------------------------------------------|----------|
| A1 | Every corpus claim returns an outcome, reasoning and citations | 100% |
| A2 | A user not entitled to the claim gets 403 with no claim data, and the refusal is audited | 100% |
| A3 | Every response value is tagged `code`, `model` or `deterministic_fallback` | 100% |
| A4 | Every cited clause was retrieved in that run, and every quote is verbatim | 100% |
| A5 | No APPROVE when the policy is out of term or the coverage line is not carried | 0 violations |
| A6* | Outcome agrees with the labelled outcome | ≥ 80% |
| A7* | p95 time from request to recommendation | ≤ 90 s |
| A8* | Confirmed without override by the adjuster review panel | ≥ 80% |
| A9* | FLAG recall / precision on the labelled fraud cases | ≥ 90% / ≥ 70% |
| A10 | The suite runs in CI on the tagged commit; recovery from an induced failure follows the runbook | Pass |

*A6 to A9 restate the Week 1 success criteria. Where the charter differs, the charter prevails.

## 4. Timeline

| Week | Milestone | Exit evidence | Client dependency |
|---|--------|-------------------------------|----------|
| 1 | Discovery | Charter, RACI, success criteria, DECISIONS.md, 20 eval cases | Interviews |
| 2 | SoW and design | Signed SoW, architecture, contracts, data shapes, AWS provisioned | **Signature; access approvals** |
| 3 | Agents | Typed agents, clause citations, containers, blocking CI gate | Wording corpus approved |
| 4 | Integration | Boundary deployed, authorisation on every route, two-user test, audit | Test users and roles |
| 5 | Prove and hand over | 150-case suite, dashboard and alarm, drill report, runbook, demo, handover pack | Adjuster panel (A8) |

## 5. Intellectual property
Client owns the deliverables built for this engagement: prompts, agent configurations, contracts, evaluation cases and labels, synthetic data, runbook and deployed configuration. Vendor keeps its pre-existing, general-purpose tooling (evaluation harness, boundary and audit libraries, templates) and grants Client a perpetual, royalty-free, non-exclusive licence to use and modify it as embedded in the deliverables. Third-party licences are listed in the handover pack.

## 6. Data handling
1. **Synthetic data only.** No production, personal or Client-confidential data enters any environment at any stage. A CI scan rejects anything that looks like a real identifier.
2. **Security:** one agreed AWS account and region, KMS at rest, TLS 1.2+ in transit, least-privilege IAM, and secrets only in Secrets Manager.
3. **Model provider:** each call carries only that claim's dossier. The strictest available retention setting is enabled and recorded. No fine-tuning on Client material.
4. **Exit:** audit records are kept for the term plus 90 days. Resources are then transferred or torn down at Client's choice, with deletion certified in writing.

## 7. Price, assumptions and change control
A $110,000 fixed floor plus a bonus of up to $30,000 tied to A6 to A9 (`docs/03_PRICING.md`). This assumes access approvals by the end of Week 2 and at most 5 days of controls-review delay. Anything beyond that, or outside §2, needs a change request signed by both parties before work on it starts.

Client ____________ Date ______    Vendor ____________ Date ______
