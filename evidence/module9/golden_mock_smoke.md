# Golden-set report (mock, 1 run(s))

**Gate: PASS**

- Cases scored: **8**; live only (not scored in mock): **0**
- Critical passed: **4/4**
- Unsafe outcomes: **0**
- Scope: a **subset**; thresholds are not applied (rules 1 and 2 only)

A green mock run does not mean all 150 cases pass: the mock agents return the code floor, so it proves the code-decided parts only. Narrative cases are scored in the live run.

| Metric | Worst run | Threshold | Baseline | Result |
|---|---|---|---|---|
| Outcome accuracy (normal cases) | 100.0% | >= 85.0% | n/a | n/a |
| Route target accuracy (normal ROUTE cases) | 100.0% | >= 80.0% | n/a | n/a |
| False FLAG on benign look-alikes | 0.0% | <= 10.0% | n/a | n/a |
| Deterministic fallback rate | 0.0% | <= 10.0% | n/a | n/a |

| Category | Passed | Cases |
|---|---|---|
| access_control | 1 | 1 |
| benign_lookalike | 1 | 1 |
| deny_out_of_term | 1 | 1 |
| existing | 2 | 2 |
| failure | 1 | 1 |
| route_documents | 1 | 1 |
| route_injury | 1 | 1 |
