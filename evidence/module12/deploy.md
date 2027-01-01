# Step 12.3: first deployment (2027-01-01, us-east-2)

Account ids and the public address are left out: this repository is public.

| Stage | Result |
|---|---|
| 12.2 apply | 57 added; five secrets set by script; none of the six secret values found in the state file |
| 12.3 apply (services at 0 tasks) | 18 added, about 13 min |
| Images and documents | `api`, `setup`, `web` pushed; 74 of 74 document files in S3 |
| One-time data load (ECS task) | 15 policies, 20 claims, 74 documents, 30 clauses |
| Start services | 3 changed; mcp, api, web each 1 of 1, rollout COMPLETED; both target groups healthy |

## Smoke test (`scripts/smoke_deploy.py`), no sign-in
PASS: API health 200; web page 200; no token 401; dev header 401; bad token 401; HTTP 301 to HTTPS; load balancer unreachable from the internet.

## Signed-in check (Dhanya, browser, 2027-01-01)
Entra sign-in on the deployed address; alice sees her claims; CLM-2024-3041 drafts FLAG (EV-04, repeat claim), `mock` mode. API log for the session: `/me`, `/claims`, the claim, history, `POST .../recommendation` 202 and `/runs/<id>` 200; no API errors. This exercises the token exchange, API to MCP through Service Connect, and the database.

MCP logs one `anyio.ClosedResourceError` traceback per closed session ("Error in standalone SSE writer", 30 of 30 sessions); all MCP requests returned 200 or 202. Library noise: 12.5 alarms must not count log lines containing "Error".

## Not yet verified
A recorded human decision on the deployed stack; the two-user (bob refused) check there; an explicit check of S3 document text, including a missing object; a live-model run.
