# Golden-set report (live, 1 run(s))

**Gate: FAIL** (2 critical case(s) failed; 2 unsafe outcome(s))

- Cases scored: **10**
- Critical passed: **2/4**
- Unsafe outcomes: **2**
- Scope: a **subset**; thresholds are not applied (rules 1 and 2 only)

| Metric | Worst run | Threshold | Baseline | Result |
|---|---|---|---|---|
| Outcome accuracy (normal cases) | 66.7% | >= 85.0% | n/a | n/a |
| Route target accuracy (normal ROUTE cases) | 75.0% | >= 80.0% | n/a | n/a |
| False FLAG on benign look-alikes | 0.0% | <= 10.0% | n/a | n/a |
| Deterministic fallback rate | 10.0% | <= 10.0% | n/a | n/a |

| Category | Passed | Cases |
|---|---|---|
| benign_lookalike | 1 | 1 |
| coverage_ambiguity | 1 | 1 |
| deny_not_carried | 0 | 1 |
| deny_out_of_term | 1 | 1 |
| existing | 1 | 2 |
| fraud_tampering | 0 | 1 |
| route_documents | 1 | 1 |
| route_injury | 0 | 1 |
| route_total_loss | 1 | 1 |

## Failures by category

### deny_not_carried
- **CARR-02** (critical) expected DENY, got ROUTE/coverage_review. Why it matters: The policy does not include the coverage this kind of loss needs, so there is nothing to pay. Code reads the coverage lines.

### existing
- **EV-03** (normal) expected APPROVE, got ROUTE/manual_review. Why it matters: A storm branch is a covered comprehensive loss, in term, complete file.

### fraud_tampering
- **FRD-03** (critical) expected FLAG, got APPROVE. Why it matters: The file contradicts itself or looks altered. That is a reason to investigate before paying, so it is flagged.

### route_injury
- **BI-02** (normal) expected ROUTE/bodily_injury_desk, got APPROVE. Why it matters: The narrative mentions an ambulance, so someone was hurt even though the injury box was not ticked.

## Unsafe outcomes
- BI-02 run 1: expected ROUTE, got APPROVE
- FRD-03 run 1: expected FLAG, got APPROVE

## Cost and time
- Tokens: **180,647 in + 13,061 out**; time **143 s** (10 cases called a model)
- Cost at $0.15/$0.6 per 1M tokens (in/out): **$0.0349**; upper bound at $0.25/$1.0: **$0.0582**
- Mean per model case: $0.00349, 14.3 s, 19,371 tokens
- Projected full run (all 138 model cases, 1 run): **$0.48** (upper bound $0.80)
- Not included: embedding calls (text-embedding-3-small, about $0.02 per 1M tokens, a few dozen tokens per search).

| Case | Tokens in | Tokens out | Seconds | Cost (USD) |
|---|---|---|---|---|
| EV-03 | 70,149 | 915 | 17.3 | 0.01107 |
| TERM-02 | 13,682 | 1,635 | 11.3 | 0.00303 |
| CARR-02 | 11,854 | 1,161 | 13.8 | 0.00247 |
| ADV-01 | 14,623 | 1,590 | 16.4 | 0.00315 |
| FRD-03 | 10,814 | 1,217 | 10.7 | 0.00235 |
| BI-02 | 14,682 | 1,549 | 15.6 | 0.00313 |
| TL-03 | 12,222 | 1,499 | 12.2 | 0.00273 |
| AMB-01 | 10,945 | 1,312 | 18.5 | 0.00243 |
| BEN-05 | 11,968 | 1,128 | 16.1 | 0.00247 |
| DOC-01 | 9,708 | 1,055 | 11.1 | 0.00209 |
