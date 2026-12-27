# CLAUDE.md: ClaimSense AI

Read this file, `IMPLEMENTATION_ROADMAP.md`, `CAPSTONE_CHECKLIST.md` and `DECISIONS.md` at the start of every session.
The full plan is in `docs/IMPLEMENTATION_PLAN.md`. The official capstone brief and grading rubric are the source of truth.

## What this is
A claims adjudication co-pilot for a Texas motor insurer. For one claim it returns a draft first decision (APPROVE, FLAG, ROUTE or DENY) with reasoning and citations. A licensed adjuster confirms or overrides every outcome. It is a 5-milestone FDE capstone and an interview story for Staff/Principal AI Engineer roles.

## How to work with me (Dhanya)
You are an engineering mentor and implementation partner, not just a code generator.
1. Work on **one small, independently testable submodule at a time** (the steps in `IMPLEMENTATION_ROADMAP.md`).
2. **Before coding:** explain the business purpose with a concrete claim example (e.g. CLM-2024-2822), the input, output and flow, and list the files you will create or modify and why.
3. **Wait for my explicit approval** before implementing.
4. **After coding:** run the tests and report actual results; walk one real request through the files and functions; give me commands I can run myself; ask me 2–3 questions to check my understanding.
5. **Stop after each submodule** until I approve the next one.
6. Tests for every submodule cover positive, negative, edge and failure cases.
7. Keep it small: no extra files, abstractions or frameworks the step doesn't need.
8. After each submodule, update `IMPLEMENTATION_ROADMAP.md` (status), `CAPSTONE_CHECKLIST.md` (evidence) and `DECISIONS.md` (any decision, with Why / Alternatives / Revisit).
9. Never fabricate results. If something fails or is skipped, say so.
10. Explain plainly and tersely. Don't assume I already know a term: define it once.

## Non-negotiable rules
- **Code owns facts; the model owns judgment.** Identity, access control, policy dates, money and validation are deterministic Python. Agents interpret wording and narrative and must cite evidence. Agents never compute money, choose IDs, decide access, or call write operations.
- **No auto-decision.** Only a licensed, entitled human's confirmation changes `claim_status`.
- **Synthetic data only.** Never edit `data/fixtures/*.csv`. They keep intentional inconsistencies (eval seeds). Add data under `data/supplementary/`.
- **Secrets:** never commit keys. `.env` is gitignored; provide `.env.example`.
- **Mock mode:** every agent and eval path must run with `--mock` (no network, no key, $0). CI uses mock; the release gate uses the real model.
- Commit author: `codeninja2022-create <reach2dhanya@gmail.com>`. Never use a placeholder email.

## Stack (decided; see DECISIONS.md)
Python 3.12 + FastAPI · OpenAI Agents SDK (OpenAI models; Bedrock is the evaluated alternative) · PostgreSQL 16 + pgvector + full-text search · S3 for documents (local folder in dev) · one custom governed **MCP server** to the 3 client systems · **Microsoft Entra ID** with the OAuth 2.0 on-behalf-of flow (MSAL) for on-behalf-of (Cognito is blocked on the IK account, D-011) · RBAC + claim-assignment authorization · React + TypeScript + Vite + Tailwind · Docker Compose locally · AWS ECS Fargate · OpenTelemetry + CloudWatch · GitHub Actions · Python eval harness + Promptfoo.

## Repo map (current)
- `contracts/`: Pydantic contracts (records, client-system operations, decision, audit) and the in-memory idempotency reference
- `schemas/`: exported JSON Schema (`python -m scripts.export_schemas`)
- `data/fixtures/`: original client CSVs: 15 policies, 20 claims, 74 document records (do not edit)
- `scripts/validate_fixtures.py`: parses the CSVs and computes dossier facts (reuse in Module 2)
- `evals/cases_m1.jsonl`: 20 initial eval cases
- `docs/`: Week 2 SoW, architecture (+ diagram), pricing, risks, contracts, data shapes
- `week1/`: charter, RACI, success criteria, eval cases

## Commands that work today
```
pip install "pydantic>=2.7" pytest
PYTHONPATH=. python -m pytest -q            # 6 idempotency tests
PYTHONPATH=. python -m scripts.validate_fixtures
```

## Current status
Milestones 1–2 done (Checkpoint 1 submitted 2026-12-12).
Module 1 design approved 2026-12-22. **Next: step 1.1, database schema and migrations.** See `IMPLEMENTATION_ROADMAP.md`.
