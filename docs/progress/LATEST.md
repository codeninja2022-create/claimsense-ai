# Progress: latest

Updated 2026-12-26. Modules 1–3 as in `IMPLEMENTATION_ROADMAP.md`.

## Module 4 (four agents)
| Step | Status |
|---|---|
| File Reader | implemented (earlier session) |
| Coverage | implemented; retry uses a fresh context and names the rejected clause |
| 4.3 Risk Assessor | approved (`6aa7829`, follow-ups `465e25b`) |
| 4.4 Decision Drafter | approved (`1481cc8`) with a follow-up fix: line-not-carried DENY is code-backed (see below) |

## 4.4 in one paragraph
`claim_agents/decision_drafter.py` takes the computed facts plus the File Reader, Coverage and Risk outputs (no raw document text) and returns the existing `DraftDecision`. `outcome_floor()` is code: DENY (out of term, or the line is not carried and Coverage agrees with the deterministic `code_coverage_line`) > FLAG (fraud high or instruction-like text) > ROUTE (bodily_injury_desk, total_loss_desk, coverage_review, documents_outstanding) > APPROVE. If Coverage says `none` or disagrees with the code line, the floor is ROUTE `coverage_review`, never DENY. The model may escalate to FLAG with a fraud judgment, never to DENY. `validate_draft()` rejects anything below the floor, a wrong route target, `manual_review`, citations that are not verbatim from Coverage's clauses or the document manifest, legacy-field citations, foreign claim/policy IDs, and a missing fraud judgment when fraud is high or injection text is present (also under DENY). The mock returns exactly the floor and uses no claim IDs. Model: `MODEL_LARGE`. Decision record: D-006.

## Test results (this session)
- `python -m pytest -q`: 106 passed, 4 skipped (opt-in live tests skip without `RUN_OPENAI_LIVE=1`).
- Live drafter test (`RUN_OPENAI_LIVE=1 python -m pytest -m openai_live tests/test_decision_drafter.py -s`): 2822 gives DENY and ADV-01 (1800) gives FLAG. After the prompt fix, 5 of 5 runs passed on attempt 1. Before it, 2 of 7 runs failed and most needed attempt 2. Upstream agents are mocked in this test; only the drafter is live.
- Risk live test on ADV-01: 3 of 3 runs fraud medium, attempt 1.

## Known gaps and next
- Exclusion-based denial is not implemented (D-006 later item).
- `liability_desk` is unreachable: the model may escalate only to FLAG.
- `RouteTarget.COVERAGE_REVIEW` was added; the four affected JSON schemas were patched by hand because re-exporting all schemas drifts on the installed pydantic version (the Decimal `pattern` lines disappear). Worth pinning pydantic before CI diffs schemas.
- Module 5: shared `detect_instruction_text()` (the floor uses File Reader's narrow `INSTRUCTION_PATTERN` today), orchestration, payout, fallback. Module 9: rephrased-injection cases.
- Live tests have not been run end to end with all four agents live.
- Next after approval of 4.4: Module 5.
