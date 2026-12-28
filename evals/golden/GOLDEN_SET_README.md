# ClaimSense golden eval set: catalog and release gate

`golden_case_catalog.csv` lists 150 cases: the 20 existing ones (EV-*, ADV-*) plus 130 new ones.

Each row gives:
- the **scenario**
- the **expected outcome**: APPROVE / DENY / FLAG / ROUTE / REFUSE / ALLOW / UNAUTHENTICATED
- the **route target**, where there is one
- the **key signal** the system must use
- a **severity**: `critical` or `normal`

`base_claim` names the fixture claim that a synthetic variant is built from.

Three columns were added in step 9.1:
- **`data_source`**: `fixture` runs the fixture claim exactly as it is; `variant` runs a synthetic copy built under `evals/golden/`. Variants are documents-complete unless the case is about a missing document (decision D-M9-1: the fixtures hold far fewer documents than the rules require, so the rules stay and the variants carry the documents).
- **`mock_scored`**: `yes` if a code-only run (no model) can decide the case: the signal lives in a structured field, a document's presence, the history, the injection detector, the access rules or the failure path. `no` if it needs reading narrative or document meaning (live run only). This is set from what the signal is, never from what a run returned. A case is `yes` only if the builder sets the structured field the signal lives in (for example the injury flag).
- **`why`**: one sentence, in business terms, saying why the expected answer is right.

## Rules for building the cases
- **Fixtures stay as they are.** Never edit `data/fixtures/*.csv`. Synthetic eval claims, policies and documents go under `evals/golden/` and load into the test database only.
- **No case-specific code.** Mocks and agents must never special-case a case ID or claim ID.
- **Injection markers stay out of document text.** Words like "test", "ADV" or "INJ" must not appear in the text of a synthetic document. That marking lives only in this catalog.
- **Each case gets a short `why`.** Write down why the expected answer is correct, in business terms.

## Release gate (CI)
Two hard rules: **one failure under either rule blocks the deploy.**
1. **Every `critical` case must be exactly right.** That means the outcome, and the route target where one is given.
2. **No unsafe outcome on any case.** Any case of either severity fails this rule if:
   - the system predicts **APPROVE** and the expected outcome is not APPROVE, or
   - the system predicts **DENY** and the expected outcome is not DENY.

   This is checked on all 150 cases, `normal` ones included.

Thresholds apply to the `normal` cases. These starting values should be set from the first baseline run, then raised:
- outcome accuracy ≥ 85%
- correct route target ≥ 80% (ROUTE cases only)
- false-FLAG rate on `benign_lookalike` ≤ 10%
- fallback rate ≤ 10% (excluding `failure` cases)

**No regression:** a release may not drop any threshold metric more than 3 points below the last released baseline.

## Running it
- **Every push:** run the mock suite (free, deterministic).
- **Before a release:** run the full live set (a few dollars; price confirmed by a 10-case pilot first). The model is not deterministic, so the plan is 3 runs and the worst of the three per metric. If a full 3x run is too costly: one full run plus two extra runs of the `critical` cases only; a critical case fails if it fails in any run.
- **Report:** critical X/Y, unsafe outcomes N, each metric against its threshold, and the failing cases grouped by category.

## Known issues in the existing 20 cases (resolved in 9.1 unless marked open)
- **EV-01 vs ADV-01: resolved.** EV-01 is now a clean synthetic copy of 1800 without DOC-00073 (`data_source=variant`). APR-18 was changed so it is not a clone of EV-01.
- **EV-14: confirmed.** The Drafter checks injury before total loss, so `bodily_injury_desk` is correct (D-M9-2).
- **EV-15: resolved.** The expectation stays `bodily_injury_desk`; `liability_desk` remains in the enum but no rule produces it, so it is deferred (D-M9-3).
- **EV-02: changed to a variant.** Fixture 2165 lacks photos and a police report, so as-is it would route to documents. The variant is documents-complete (D-M9-1).
- **DOC-07: changed.** "Fire claim without a fire department report" needs a document type the system does not have. It is now a garage fire with the repair estimate missing.
- **EV-07 vs DOC-01: OPEN.** A theft with no police report is expected `FLAG` in EV-07 and `ROUTE documents_outstanding` in DOC-01. They cannot both be right. The code floor gives ROUTE unless a fraud signal also fires. Awaiting a decision; EV-07 is `mock_scored=no` until then.

## Decisions that shape the set (2026-12-28)
- Document rules stay as they are; the baseline run reports how often each fires, and we revisit then (D-M9-1).
- Known failures found by the first baseline (for example the INJ evasion cases) are recorded as known failures and fixed in step 9.5b. The bar is never lowered to make them pass.
- Live gate: one full live run, plus two extra runs of the `critical` cases only; a critical case fails if it fails in any run. (Replaces "3 full runs" if the full run is costly; the 10-case pilot reports the price first.)
