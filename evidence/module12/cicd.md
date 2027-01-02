# Step 12.4: first automated deploy (2027-01-01, commit eb9954a)

Run: https://github.com/codeninja2022-create/claimsense-ai/actions/runs/53198152667

| Check | Result |
|---|---|
| Order | backend (tests + mock golden gate) and frontend, then deploy (6 min 24 s) |
| Migration task | `migrated; role passwords set`; data not reloaded |
| Services | mcp, api, web: revision 2, image of eb9954a, 1 of 1 running |
| Smoke test from the GitHub runner | 7/7 PASS |
| Public log | no account id or application address |
| `terraform plan` afterwards | no changes (the deploy owns the task definition) |

Not yet exercised: a failed migration or an ECS rollback on AWS (unit tested only; rollback is the 12.6 drill), and a signed-in browser check on this release.
