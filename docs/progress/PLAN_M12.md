# Module 12 plan: AWS deployment, reliability, incident drill (approved 2026-12-31)

Decisions: D-024 (us-east-2, CloudFront, Terraform, WAF toggle), D-025 (one API task).

## Shape
CloudFront (`*.cloudfront.net`, WAF rate limit toggle) → VPC origin → internal ALB → API task (`/claims*`, `/runs/*`, `/me`, `/review-queue`, `/siu/*`, `/healthz`) and frontend task (everything else). API → MCP task by ECS Service Connect (no load balancer). API and MCP → RDS PostgreSQL 16 db.t4g.micro (private subnets). MCP → S3 documents. Fargate tasks in public subnets with public IPs and no inbound from the internet; no NAT gateway. Images in ECR. Secrets in Secrets Manager, values set by script, never in git or Terraform state. One API task (D-025).

## Steps (stop after each)
| Step | Scope |
|---|---|
| 12.0 | Probe: create and destroy one of each resource the account might block (`infra/probe/`) |
| 12.1 | Code: redirect URI as a build setting, same-origin API URL, `/healthz`, S3 document reader in MCP (local kept for dev), separate `setup` image, mock-only run delay. Tests |
| 12.2 | Terraform: network, RDS, ECR, S3, secrets, least-privilege IAM |
| 12.3 | Services, ALB, CloudFront, WAF toggle (`enable_waf`), one-time data and corpus load, document upload, Entra redirect URI, smoke test |
| 12.4 | GitHub Actions deploy through OIDC, only after tests, mock golden gate and frontend pass. Live gate stays manual (D-023) |
| 12.5 | CloudWatch logs, alarms, budget alert, load test |
| 12.6 | Rollback drill, evidence export, teardown script, cost record, runbook, docs |

## Rules that must hold
- **Data load runs once.** `ingest.py` overwrites `claim_status`; deploys run only migrations and role passwords.
- **Evidence export comes first in teardown** (added at approval): `scripts/export_evidence.py` writes decisions, audit rows and run records to `evidence/module12/`. The database is private, so it runs as a one-off ECS task. Teardown stops if the export fails or is empty when rows were expected.
- **Teardown** asks for the stack name, then `terraform destroy`, then lists leftovers. It permanently deletes the deployed database.
- **Migrations are not reversed** on rollback, so they stay backward-compatible.
- **WAF** is on during demo and grading.

## Findings from 12.0 (`evidence/module12/probe.md`)
- RDS backup retention must be 1 day on the Free plan (7 was refused).
- The WAF rule blocks by source IP, so a load test from one laptop would trip a low limit. 12.3 sets the real limit (default 2000 per 5 minutes, configurable); 12.5 sizes the test under it or turns the rule off for the load run, and records which.

## From 12.1, for 12.2 and 12.3
- MCP task role: `s3:GetObject` on `documents/claims/*` **and** `s3:ListBucket` on the bucket, with no prefix condition (a GetObject carries no prefix, so a condition would never match); the bucket holds documents only. Without ListBucket, S3 answers a missing object with AccessDenied, which the reader treats as a failure, not as "no text". Check both cases on the deployed stack.
- MCP env `DOCUMENT_BUCKET`; upload `data/documents/claims/` to the same key layout.
- Database URLs carry no password; each task gets `PGPASSWORD` from Secrets Manager (checked locally with the API image as `claimsense_app`).
- Images: `claimsense-api` (API and MCP), `claimsense-setup` (`Dockerfile.setup`), `claimsense-web` (frontend build args, `VITE_API_URL=/`).
- Setup task: `python -m scripts.cloud_setup load` once, `migrate` on each deploy, `oids` to remap users.

## 12.3 order (services start with 0 tasks)
1. `python -m scripts.deploy tfvars`, then apply with `services_enabled=false` (load balancer, CloudFront, WAF, task definitions).
2. `deploy images` (the web image needs the CloudFront address), `deploy documents`, `deploy setup load`.
3. Apply with `-var services_enabled=true`, add the redirect URI in Entra, run `scripts.smoke_deploy`, sign in and check one claim.
`services_enabled=false` later stops the Fargate and task IP charges; load balancer, database and WAF keep billing.

## For 12.5
- MCP writes a harmless `ClosedResourceError` traceback per closed session: alarm on load balancer and task metrics, not on log text.

## SLOs (load test, 12.5)
Recommendation median under 20 s and 95% under 40 s (about 20 live runs; a rough p95, say so in the report). Reads p95 under 500 ms (assumed p95). The 429 cap holds at 4 (burst of 6+ different claims). Errors under 1%, expected 429s counted separately. Reads do a token exchange each time: measure first, cache only if the target is missed.

## Manual steps (Dhanya)
Add the CloudFront address as a single-page app redirect URI on `claimsense-web`; GitHub repo variables and `OPENAI_API_KEY` secret; run apply, secret and teardown scripts with profile `personal`; device-code sign-in for the load test; dispatch the live gate.

## Cost (estimate, list prices not re-checked)
About $82 a month ($2.70 a day) always on, plus about $6 while WAF is on. Free plan: $120 credits, expiry 2027-06-30. Tear down between sessions.
