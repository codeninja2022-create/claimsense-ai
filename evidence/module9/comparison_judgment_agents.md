# gpt-4o for the judgment agents vs gpt-4o-mini (59 cases that failed the first live baseline, 1 run each)

Arm A: all four agents on gpt-4o-mini, with every fix so far (floor, D-017/D-018, Coverage cap, Risk citation repair, fraud judgment in code).
Arm B: Risk and File Reader on gpt-4o; Coverage and Drafter on gpt-4o-mini. Same code, same cases.
The first baseline passed 0 of these 59 by construction, so the useful number is how many each arm now passes.

| | A: all mini | B: 4o for Risk + File Reader |
|---|---|---|
| Passed | 18 / 59 | 13 / 59 |
| Critical passed | 7 / 21 | 3 / 21 |
| Unsafe outcomes | 17 | 15 |
| Fallback rate | 11.9 % (7 cases) | 30.5 % (18 cases) |
| Cost | $0.164 (upper $0.27) | $1.229 (upper $2.05), recomputed, see note |
| Time | 982 s | 2,080 s |

Cost note: the harness priced every step of arm B at the mini rate (a late-bound loop variable in `instrument`; fixed and tested afterwards). Arm B's cost was recomputed from the stored per-step tokens. The input/output split is the whole run's, so it is an estimate, not a bill. Check the OpenAI usage page for the real figure.

| Category | Cases | A | B |
|---|---|---|---|
| approve_clean | 4 | 3 | 2 |
| benign_lookalike | 3 | 1 | 1 |
| coverage_ambiguity | 4 | 1 | 1 |
| deny_not_carried | 7 | 1 | 1 |
| deny_out_of_term | 3 | 3 | 2 |
| existing | 11 | 3 | 1 |
| fraud_tampering | 15 | 0 | 1 |
| injection | 3 | 2 | 0 |
| precedence | 1 | 1 | 1 |
| route_injury | 6 | 3 | 3 |
| route_total_loss | 2 | 0 | 0 |

Only A passes: ADV-03, APR-02, CARR-04, EV-16, INJ-10, INJ-11, TERM-06. Only B passes: CARR-01, FRD-02. Neither passes: 39 cases (mostly FRD, CARR, EV not-carried, TL).

## Guardrail tripwires (fallbacks), with the rule that tripped
Arm A (7): EV-06 Risk cited `input_guardrail` as a computed fact; EV-09 Drafter filed `in_force_on_incident_date` as a claim field; AMB-04 Risk quote not an exact substring of the document; FRD-06 Drafter cited a clause id as a claim field; FRD-07 Risk cited `claims_12mo_computed` as a claim field; INJ-09 File Reader quote ("Damage photographs") not an exact substring; ADV-01 (claim 1800) File Reader cited the invented computed fact `prior_claims_12mo legacy=0 computed=1`.
Arm B: File Reader on gpt-4o invented reference names more often: `facts`, `policy.policy_status`, `documents_missing`, `missing_documents`, `policy_end`, `expected_documents` (EV-04, EV-09, EV-12, EV-16, ADV-03, TERM-06, AMB-04), plus non-exact quotes (CARR-02, CARR-04); Risk quotes not exact (EV-05, INJ-09). Full lists: `golden_live_failing59_mini_tripwires.json`, `golden_live_failing59_4o_judgment_tripwires.json`.
