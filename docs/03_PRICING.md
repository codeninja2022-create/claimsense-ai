# Pricing model: ClaimSense pilot (five weeks)

Built on the course pricing worksheet: cost first, then price. The price has to clear the cost. All figures are USD, excluding tax, and illustrative for the capstone.

## 0. Assumptions (each one moves the number)

| # | Assumption | If wrong |
|---|---|---|
| P1 | Team of 2: lead FDE (25 days at $1,900) and engineer (25 days at $1,100), giving a **blended rate of $1,500/day** and capacity of 50 person-days | Rate × days scales linearly |
| P2 | Synthetic data only. No production integration, no PII review, no penetration test | A real integration adds 2–4 weeks and a security review |
| P3 | Client provides access approvals (AWS account, OpenAI key, policy wording sign-off) by the end of Week 2 | Each week of slip costs about $7.5k (see §2) |
| P4 | Two or more licensed adjusters give about 4 hours each in Week 5 for the confirmation-rate panel (acceptance A8) | A8 can't be measured and the bonus line for it lapses |
| P5 | Cloud and model usage are pass-through at cost, capped at **$1,000**: AWS ≈ $250–400 for 5 weeks (Fargate, small RDS, ALB, DynamoDB on-demand) and OpenAI ≈ $300–500 (150 cases × ~15 CI runs × 4 agents) | Above the cap needs written approval |
| P6 | One review round per deliverable | Extra rounds go through change control |

## 1. Estimate: cost basis

Days are person-days. Low = low days × 1.0. Expected = midpoint × risk. High = high days × risk.

| Milestone | Size | Day range | Risk | Days (low / exp / high) |
|---|---|---|---|---|
| M1 Discovery and scoping | S | 3–5 | 1.1 | 3 / 4.4 / 5.5 |
| M2 SoW, architecture, contracts, data shapes, AWS | M | 5–7 | 1.2 | 5 / 7.2 / 8.4 |
| M3 Four agents, retrieval with citations, CI eval gate | L | 9–13 | 1.4 | 9 / 15.4 / 18.2 |
| M4 Data boundary, authorisation, audit | M | 5–8 | **1.5** | 5 / 9.75 / 12.0 |
| M5 150-case evals, dashboard and alarm, drill, runbook, handover | L | 8–11 | 1.3 | 8 / 12.35 / 14.3 |
| **Total** | | 30–44 | | **30 / 49.1 / 58.4** |

M4 has the highest risk factor because it is where controls review happens. M3 is next, because model behaviour on the adversarial cases is the main unknown.

**Estimated cost (low / expected / high): $45,000 / $73,650 / $87,600.** The expected case uses 49 of the 50 available days, so the schedule has no slack. That is why the buffer below is priced separately and not hidden in the estimate.

## 2. Access-politics buffer
Assume **5 business days** of delay waiting on the AWS account, OpenAI key approval, and the client's controls review of the MCP server (the governed door) design. During the wait the team continues on fixtures, eval cases and contract mocks at about 50% productivity. The result is 2 people × 5 days × 50% lost × $1,500 = **$7,500**. Beyond 5 days, change control applies (SoW §7).

## 3. The three pricing models

| Model | You bill on | Risk sits with | When to pick it | Fit here |
|---|---|---|---|---|
| T&M with a cap | Days worked, up to a ceiling | Shared | Scope still fuzzy | Discovery was strong, so this leaves margin on the table |
| Fixed price | The scoped milestone set | Vendor | Discovery was strong | Good fit, but gives the board no link to results |
| Outcome-based | A business result | Shared, tied to results | The result is clean and measurable | Too risky alone: 5 weeks of synthetic data gives no business result to bill on |

## 4. Price the pilot three ways

| Model | Number | Notes |
|---|---|---|
| T&M with cap | **$1,500/day, cap $95,000** | Cap = high cost + buffer. At the cap, margin ≈ 0%, so the vendor carries the overrun |
| Fixed price | **$116,000** | (Expected cost + buffer) ÷ 0.70, a 30% target margin |
| Outcome-based | **$60,000 base + $20,000 per success criterion met (max $140,000)** | Base below expected cost: the vendor loses money if 0–1 criteria are met |
| **Fixed floor + outcome bonus** | **$110,000 floor + up to $30,000 bonus ($7,500 each for A6, A7, A8, A9)** | **Recommended.** Ceiling $140,000 |

**How the bonus is measured.** At handover, on the held-out evaluation set the system was not tuned on, run in CI on the tagged commit. A6: decision accuracy ≥ 80%. A7: p95 latency ≤ 90 s. A8: adjuster confirmation without override ≥ 80%. A9: FLAG recall ≥ 90% and precision ≥ 70%. These are binary per criterion, and the CI report is the evidence. Hard gates A1 to A5 and A10 are conditions of the floor, not of the bonus: a pilot that leaks data or approves an out-of-term claim has not been delivered.

**Payment schedule (floor).** 30% on signature, 30% on M3 exit (pipeline running under change control), 40% on handover acceptance. The bonus is invoiced 10 business days after handover.

## 5. Recommendation
**Chosen model: fixed floor + outcome bonus.**
Procurement gets a hard ceiling ($140k plus at most $1k pass-through). The board gets a payment tied to the four numbers it already signed off in the charter. The floor covers the expected cost and the access buffer while approvals resolve. The vendor earns the upside only if the co-pilot is measurably right, fast and trusted by adjusters, which is the alignment a regulated insurer wants to see.

## 6. Margin check
Margin = price − cost − access buffer.

| Scenario | Price | Cost | Margin | % of price |
|---|---|---|---|---|
| Floor, expected cost | $110,000 | $73,650 | $28,850 | 26% |
| Floor, high cost | $110,000 | $87,600 | $14,900 | 14% |
| Floor + full bonus, expected cost | $140,000 | $73,650 | $58,850 | 42% |
| Fixed price, expected cost (comparison) | $116,000 | $73,650 | $34,850 | 30% |

**Revenue per engineer** (2 engineers × 5 weeks, annualised over 46 billable weeks): floor only ≈ **$506k per engineer per year**, floor + full bonus ≈ **$644k**. The worksheet's sanity band is $0.6–1.0M per engineer per year.

**Pushback, stated plainly:** at the floor alone this pilot is below the revenue-per-engineer band. It reaches the band only if three or more bonus criteria are met. That is acceptable as a land deal, where the follow-on is a production integration roughly 3–4× this size, but not as a standalone engagement. If the client wants a lower floor, cut scope rather than rate: dropping the optional DMS document-request write (about 2 days) and limiting the UI to a single review screen (about 2 days) saves about $6k.
