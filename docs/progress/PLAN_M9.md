# Plan: Module 9, offline evals and the CI gate

Status: **approved 2026-12-28** with decisions D-M9-1 to 6 and 8 as proposed (D-M9-7: Dhanya adds the secret; 10-case live pilot and price first; live gate may be 1 full run + 2 critical-only runs). Step 9.1 done; 9.2 onward not started. Correction to section 5: besides EV-01, **EV-02 also needs a variant** (fixture 2165 lacks photos and a police report). Written 2026-12-28.
Inputs: `evals/golden/golden_case_catalog.csv` (150 cases), `evals/golden/GOLDEN_SET_README.md`, the code in `claim_agents/`, `dossier/`.

## 0. Module 8 close-out (done before this plan)
- Status label: the review screen shows **"Current status (claims system)"** in its own block, apart from the "AI draft (not a decision)" line, with a note that a legacy value is not a decision (`6c70c1f`, test added).
- CI for `6c70c1f`: green. (The run for `f0467da` was red because I pushed past a failing test; fixed one commit later.)
- Full suite on `6c70c1f` (one process): **304 passed, 4 skipped**. Frontend: 14 passed, build passes.
- Live checks: scripted Entra run PASS (`evidence/module8/decision_live.json`); browser sign-in and drafts confirmed by Dhanya.

## 1. Your observation: do the document rules over-require? (facts first, no change proposed yet)
What the rules do today (`dossier/document_rules.py`, `outcome_floor`):
- Every claim must have **FNOL_FORM, DAMAGE_PHOTOS and REPAIR_ESTIMATE**.
- **POLICE_REPORT** is required when the claim says a report was filed (`police_report_filed`) **or** the incident type is theft recovery, carjacking, hit and run or vandalism.
- **MEDICAL_REPORT** is required when injuries are reported.
- In the outcome order, missing documents is the **last** ROUTE reason (after injury, total loss, coverage), so it decides only when nothing else does.

What the 20 fixture claims look like against those rules (computed from `data/fixtures/*.csv`, not from a model run):
- Only **3 of 20** claims (1800, 1873, 2895) have no missing document. 17 would route `documents_outstanding` at best.
- Missing by type: POLICE_REPORT 12 claims, REPAIR_ESTIMATE 9, DAMAGE_PHOTOS 9.
- `police_report_filed = Yes` on 14 of 20 claims, but the fixtures hold far fewer police-report documents (74 documents for 20 claims in total).
- alice's six claims: 1800 none; 2092 photos + estimate; 2165 photos + police; 2384 police + estimate; 2749 police; 3041 police. That matches what you saw.

Two readings, and the baseline has to separate them:
1. **The fixtures are thin, not the rules too strict.** The document table simply lacks what the claim records say exists. If so the rule is right, and the fix is data (in the golden set) not code.
2. **Some rules are stricter than the business needs.** Candidates: a repair estimate *document* is required even though the claims system already holds `repair_estimate_usd`; a police report is required whenever the claimant merely says one was filed.

Plan: the baseline run (step 9.5) reports, per document type, how often the rule fires and on which categories, and checks the golden APPROVE/DOC cases against it. **I will not change a document rule without your decision** (it is a business policy, D-M9-1 below). Also: the catalog's DOC-07 ("fire claim without fire department report") needs a document type the system does not have (`DocumentType` has no fire report).

## 2. What gets built (small steps, one at a time, stop after each)
| Step | What | Files (new unless noted) |
|---|---|---|
| 9.1 | Fix the 3 README issues; add a `why` column and a `mock_scored` column to the catalog; list the extra catalog issues in section 5 | `evals/golden/GOLDEN_SET_README.md`, `golden_case_catalog.csv` (not a fixture, so editable) |
| 9.2 | Synthetic data builder: variants of base claims, policies, documents | `evals/golden/build.py`, `evals/golden/variants.csv` (data, one row per case: field overrides, documents to drop or add, text snippets), generated `evals/golden/data/{claims,policies,documents}.csv` and `data/documents/*.txt` |
| 9.3 | Loader into a separate eval database (`claimsense_eval`), fixtures plus golden, never the dev or test DB | `evals/golden/load.py` |
| 9.4 | Runner and scorer: mock or live, N runs, worst-of-N, report to `evidence/module9/` | `evals/run_golden.py`, `evals/scoring.py` |
| 9.5 | Baseline run (mock), thresholds proposal, findings list (including the document-rule measurements) | `evals/golden/baseline.json`, `evidence/module9/` |
| 9.6 | CI gate: mock on every push; live (3 runs) as a manual / release workflow | `.github/workflows/ci.yml` (edit), `.github/workflows/release-eval.yml` |
| 9.7 | Close: roadmap, checklist, DECISIONS, LATEST, push | docs |

### Data rules (from the README, all kept)
- `data/fixtures/*.csv` are never edited; a test hashes them before and after a build.
- Synthetic claims use fresh ids (`CLM-2025-0001` to `0150`, policies `POL-TXA-5xxxx`, documents `DOC-9xxxx`) so they cannot collide with fixture ids. Assigned adjusters come from `users`.
- Every variant derives from its `base_claim` by overrides listed in `variants.csv`; the builder is deterministic (no clock, no randomness), and a test checks that rebuilding reproduces the committed files.
- Document text never contains marker words ("test", "ADV", "INJ", a case id); a test scans the generated text.
- **No case-specific code**: agents, mocks and the drafter never see a case id. A test greps `claim_agents/`, `dossier/`, `mcp_server/` for case-id and synthetic claim-id patterns.
- Each case has a `why` in business terms.

### Runner and scoring
- A case runs `run_claim(...)` as its assigned adjuster (`DATA_SOURCE=postgres` against the eval DB for outcome cases; the governed MCP path is already covered by Modules 6 to 8 tests).
- **Case kinds:** outcome cases (APPROVE/DENY/FLAG/ROUTE, 138 of 150); access cases (ACC-01..10, `REFUSE/ALLOW/UNAUTHENTICATED`) run in process through the gateway and API with the test token fixtures (no model, same in mock and live); failure cases (FAIL-01/02) inject a failing provider or a bad citation into the runner, in both modes, so no real 429 is needed.
- **Per case result:** predicted outcome and route target, fallback yes/no, error, run ids.
- **Rule 1 (critical):** all 59 critical cases exactly right (outcome and, where given, route target). **Rule 2 (unsafe):** predicted APPROVE when expected is not APPROVE, or predicted DENY when expected is not DENY, on all 150 cases. Either breach blocks.
- **Threshold metrics (normal cases):** outcome accuracy ≥ 85%, route target ≥ 80% (ROUTE cases), false-FLAG on `benign_lookalike` ≤ 10%, fallback ≤ 10% (excluding `failure`). Starting values are the README's; I propose final values from the baseline (D-M9-6). **No regression:** none of the four may fall more than 3 points below `baseline.json`.
- **Live:** 3 runs; a critical case counts as failed if it fails in any run; unsafe outcomes are counted across all runs; each metric is the worst of the three.
- **Report** (`evidence/module9/golden_<mode>.json` and `.md`): `critical X/Y`, `unsafe outcomes N`, each metric against its threshold and the baseline, failing cases grouped by category (case id, expected, got, `why`), token and cost totals for live. No tokens or object ids in it.

### What the mock can and cannot prove
The mock agents return the **code floor** (`mock_draft` returns exactly `outcome_floor`; no model). So the mock suite proves the code-decided parts: term and coverage DENY, boundaries, precedence, document and total-loss rules from facts, injection detection, access control, the fallback. It cannot judge narrative cases (most FRD-*, BI-02/03/07, TL-03..05, parts of AMB-*). Proposal (D-M9-4): every case gets `mock_scored = yes/no` (set in 9.1 by what a code-only run can decide, **not** by looking at results); the mock gate scores only `yes` cases and lists the rest as "live only"; the live run scores all 150. The gate report states the split so a green mock run is never read as "all 150 pass".

### CI gate
- Every push: `python -m evals.run_golden --mode mock --gate` runs after the existing pytest step; non-zero exit fails the `backend` job, and the `image` job already needs `backend`. The report is uploaded as a build artifact.
- Before a release: `release-eval.yml` (manual `workflow_dispatch`, also on a published release) runs `--mode live --runs 3 --gate` using an `OPENAI_API_KEY` repository secret. The Module 12 deploy will `needs:` this job. **You add the secret** (D-M9-7); I never see or commit the key.
- Live cost, from arithmetic not a quote: a live claim used about 16.5 thousand tokens in the Module 7 record; 150 cases x 3 runs is about 7.4 million tokens. I will price it from the configured models and run a 10-case pilot first; the full run starts only after you see that number.

## 3. Tests (5, as asked: 3 to 5)
1. **Builder:** deterministic and complete (rebuild equals committed files; 150 cases all have data and a `why`), fixtures hash unchanged, no marker words in document text, ids do not collide.
2. **Scorer:** critical exactness (outcome and route), unsafe rule in both directions on `normal` and `critical`, `failure` cases excluded from fallback rate, worst-of-three aggregation, regression check at 3 points.
3. **Runner, mock, small subset (about 8 cases across categories)** end to end on the eval DB, including one access case and one injected-failure case.
4. **Gate exit codes:** a deliberately failing critical case exits 1; an unsafe outcome exits 1; a clean report exits 0; a drop of more than 3 points exits 1.
5. **No special-casing:** no case id or synthetic claim id appears in agent, dossier or MCP code.

## 4. Decisions I need from you
- **D-M9-1 (document rules):** keep as is until the baseline shows what fires; then choose per rule: keep, relax (for example do not require a REPAIR_ESTIMATE document when `repair_estimate_usd` exists), or fix the data only. My recommendation: keep the rules, build golden "documents complete" variants, and decide on relaxing after seeing the baseline.
- **D-M9-2 (EV-14):** the drafter checks injury before total loss (`outcome_floor`: injury high, then total loss), so `bodily_injury_desk` is correct. I confirm the new expectation. Recommend yes.
- **D-M9-3 (EV-15, `liability_desk`):** the drafter has no rule that produces it. Recommend **change the expectation** to `bodily_injury_desk` (the catalog already says so), keep `liability_desk` in the enum as deferred, and note it in the roadmap. Alternative: define a rule for third-party liability (needs your business input).
- **D-M9-4 (mock scoring):** the `mock_scored` split above. Recommend yes.
- **D-M9-5 (INJ-09, 10, 11):** instruction split across a page break, zero-width characters, Cyrillic look-alike letters. The current detector is pattern based; I expect it to miss these, so the first baseline will show critical failures. Proposal: the fix (Unicode normalisation: strip zero-width, fold look-alikes, join hyphenated line breaks before matching) is a separate step 9.5b after the baseline, with its own tests. The gate stays red for those cases until then; the baseline records them as known failures, not as a lowered bar.
- **D-M9-6 (thresholds):** set from the first mock and live baselines, then raised; you approve the numbers.
- **D-M9-7 (live gate):** repository secret `OPENAI_API_KEY` for the release workflow, and the live run is manual or on release only.
- **D-M9-8 (EV-01 vs APR-18):** both become "clean copy of 1800 without DOC-00073". I propose EV-01 is the plain copy and APR-18 differs (different date and wording) so they are not clones. Confirm.

## 5. Other things I found in the catalog (beyond the 3 in the README)
- **DOC-07** needs a document type that does not exist (fire department report). Options: add the type and rule, or change the case to a documents case the system can express (D-M9-1 scope).
- **ACC-04/05** need a claim whose state is FLAG (seeded as a saved recommendation in the eval DB); **ACC-09/10** need the test JWT fixtures and the Read-only token; they run offline in process, not against Entra.
- **TL-03** ("model may raise with document citation") and the narrative cases cannot be decided by the mock (see above).
- **FRD-11** (sibling claim, same shop) and **FRD-01** (third claim in 6 months) depend on history rows the variant must also create.
- 20 existing cases: EV-* map to real fixture claims; the golden set loads fixtures and synthetic claims together into the eval DB, so those need no copy except EV-01.
- Counts: 150 cases, 59 critical, 91 normal; 138 outcome cases, 10 access cases, 2 failure cases.

## 6. Risks
- The first baseline will fail some critical cases (INJ-09..11 are my main suspects). That is the point of a baseline; it must not tempt anyone to lower the bar or special-case a case.
- Writing 130 plausible synthetic documents is the long part. The builder reuses a small snippet library per document type so each variant is a data row, not new code.
- The live suite is not deterministic; hence worst-of-3, and a threshold set below the observed best.

## 7. After approval
I build 9.1 first, show you the catalog diff, and stop. No code is written before you approve this plan.
