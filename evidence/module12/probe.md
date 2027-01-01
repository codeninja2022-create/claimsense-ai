# Step 12.0: AWS account probe (2026-12-31, us-east-2, `infra/probe/`)

Created one of each resource the account might block, tested the path, destroyed everything. Nothing of the application was deployed.

| Check | Result |
|---|---|
| RDS with 7-day backups | **Refused**: `FreeTierRestrictionError`, retention exceeds the free tier maximum |
| RDS db.t4g.micro, 1-day backups | Created (PostgreSQL 16.16, private, encrypted) |
| Fargate one-off task to private RDS | Exit 0: pgvector 0.8.6 created, SSL on, `CREATE ROLE` and `ALTER ROLE ... PASSWORD` worked |
| Secrets Manager values injected into the task | Yes (RDS-managed password and a second secret) |
| Fargate service, no NAT gateway | 1 of 1 running; public image pulled over the task's public IP; 0 NAT gateways |
| CloudFront → VPC origin → internal ALB → task | `https` 200, certificate verified; `http` 301 to `https` |
| ALB reached directly from the internet | Timed out (internal scheme) |
| WAF rate limit (100 per 60 s per IP), 4 bursts of 150 | Burst 1: 150×200. Bursts 2 to 4: 150×403 |
| `aws ecs list-clusters` in us-east-1 | Denied by the organization's region policy |
| GitHub OIDC provider and role, IAM roles, ECR repo, S3 bucket, Service Connect namespace, alarm, budget | Created |
| Destroy | 41 resources destroyed; state empty; a sweep of the services used found nothing left (two budgets that predate the probe remain) |

## Not tested
Image push to ECR; a task reading S3 through its task role; GitHub actually assuming the role (needs a workflow); one service calling another through Service Connect; `enable_waf=false`.

## Timings
VPC origin 9 min, CloudFront distribution 6.5 min, RDS 7.5 min, destroy 12 min.
