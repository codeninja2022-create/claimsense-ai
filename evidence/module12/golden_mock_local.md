# Golden-set report (mock, 1 run(s))

**Gate: PASS**

- Cases scored: **120**; live only (not scored in mock): **30**
- Critical passed: **57/57**
- Unsafe outcomes: **0**
- Scope: the full set for this mode

A green mock run does not mean all 150 cases pass: the mock agents return the code floor, so it proves the code-decided parts only. Narrative cases are scored in the live run.

| Metric | Worst run | Threshold | Baseline | Result |
|---|---|---|---|---|
| Outcome accuracy (normal cases) | 100.0% | >= 90.0% | 100.0% | ok |
| Route target accuracy (normal ROUTE cases) | 100.0% | >= 80.0% | 100.0% | ok |
| False FLAG on benign look-alikes | 0.0% | <= 10.0% | 0.0% | ok |
| Deterministic fallback rate | 0.0% | <= 5.0% | 0.0% | ok |

Agent failures (the fallback-rate metric counts all of them): **2** case run(s), of which **0** returned the code floor (DENY, FLAG or a specific ROUTE desk, generated_by=code) and **2** are unresolved fallbacks (ROUTE manual_review).

| Category | Passed | Cases |
|---|---|---|
| access_control | 10 | 10 |
| approve_clean | 20 | 20 |
| benign_lookalike | 12 | 12 |
| deny_not_carried | 7 | 7 |
| deny_out_of_term | 11 | 11 |
| existing | 19 | 19 |
| failure | 2 | 2 |
| fraud_tampering | 1 | 1 |
| injection | 15 | 15 |
| precedence | 7 | 7 |
| route_documents | 7 | 7 |
| route_injury | 5 | 5 |
| route_total_loss | 4 | 4 |

## Citation repairs (made in code, never silently)
- Total: **0** in 0 case(s); by kind: none
