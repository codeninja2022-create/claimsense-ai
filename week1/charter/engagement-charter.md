# Engagement charter: ClaimSense AI

**Client:** a Texas motor insurer. **Engagement:** five weeks, forward-deployed engineering. **Date:** 2026-12-12.

## The problem
Adjusters spend a lot of time on each claim, checking three systems by hand. Decisions are inconsistent and the reasons aren't recorded, so mistakes happen, like approving claims after the policy ended. Fraud is judged by a score, so red flags in the story get missed.

**Evidence from the client's own data (20 claims):**
- Two claims were approved after the policy had ended: CLM-2024-2822 (3 days after the end date, while the policy still said "Active") and CLM-2024-2530 (a year after expiry).
- CLM-2024-3041 is a fender-bender on a car that was a total loss 7 days earlier (CLM-2024-1946). Its fraud score was 0.11, so it looked safe. The score looks at each claim alone and never connects the two.

## What we will build
A co-pilot that reads one claim and suggests a first decision (APPROVE, FLAG, ROUTE or DENY), with the reasons and the evidence behind it. A licensed adjuster confirms or changes every suggestion. The AI never decides on its own.

## The three client systems and how we connect

| System | What's in it | Integration point |
|---|---|---|
| **Claims system** | Claims: what happened, repair cost, the assigned adjuster | **Read** the claim and its history. **Write** the AI's suggestion and the adjuster's final decision |
| **Policy system** | Policies: dates, coverage, deductibles, and the policy wording | **Read only** |
| **Document store** | Police reports, photos, medical reports, repair estimates | **Read**. Draft "missing document" requests for the adjuster to approve |

**Hardest access:** the document store. It holds medical reports and police reports, which are health and personal data, so privacy and compliance guard it heavily, even though technically it's just files.

## Fixed constraints (from the brief)
1. Identity, access control, policy dates and money are handled in code, never by the AI.
2. Every AI judgment cites the evidence it relied on.
3. Synthetic data only: no real or personal data at any stage.

## First slice
The first decision on one claim, with reasons and evidence, confirmed by an adjuster. Paying claims and contacting claimants are out of scope.

## Related files
`stakeholders.md` · `success-criteria.md` · `../DECISIONS.md` · `../eval-cases.md`
