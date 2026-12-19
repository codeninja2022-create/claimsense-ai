# Success criteria

Each criterion has a metric, a threshold and the population it's measured on.

| # | Area | Criterion |
|---|---|---|
| 1 | **Decision accuracy** | The suggestion matches the labelled correct outcome on **≥ 80%** of the 150-case test set |
| 2 | **Pipeline latency** | **95% of claims** get a suggestion in **≤ 90 seconds**, measured end to end on the test set |
| 3 | **Adjuster confirmation rate** | Adjusters accept the suggestion without changes on **≥ 80%** of the test claims they review |
| 4 | **Fraud routing accuracy** | Catches **≥ 9 of 10** labelled fraud cases, and **≥ 7 of 10** FLAGs are real fraud, on the labelled fraud test claims |
| + | **Do no harm** | The AI suggests APPROVE when the policy had ended or doesn't cover the loss: **0 times**, across all test claims |

**Why these numbers.** About 2 in 10 suggestions may be wrong, and that's acceptable because a human checks every one. Agreement can't be higher than accuracy: adjusters should change the wrong ones. No fraud check catches everything without flagging many honest people, so fraud uses two numbers.
