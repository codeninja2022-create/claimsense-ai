# ClaimSense AI

Claims adjudication co-pilot for a motor insurer: for one claim, returns a draft first decision
(APPROVE / FLAG / ROUTE / DENY) with reasoning and cited evidence. A licensed adjuster confirms or overrides.
Deterministic code owns identity, access, dates and money; the model owns interpretation.

| Week | Milestone | Status | Where |
|---|---|---|---|
| 1 | Discovery and scoping | done | `week1/` |
| 2 | SoW, pricing, architecture | done (cloud account pending) | `docs/`, `contracts/`, `schemas/`, `data/` — see `README_M2.md` |
| 3 | Production agents | next | |
| 4 | Integration and access | | |
| 5 | Evaluation and handover | | |

## Setup gotcha: keys live in `.env` only
Never set `OPENAI_API_KEY` (or any other secret) with `setx` or as a Windows/system environment variable. The code loads `.env` with `load_dotenv`, which **does not override** a variable that already exists, so an old key saved with `setx` silently beats the one in `.env`. This cost us a run that failed with HTTP 429 (spend limit) while `.env` held a good key. Put keys in `.env` (gitignored) and nothing else. If a key seems ignored, check for a stale one: PowerShell `[Environment]::GetEnvironmentVariable("OPENAI_API_KEY", "User")`, and remove it with `[Environment]::SetEnvironmentVariable("OPENAI_API_KEY", $null, "User")`, then open a new terminal.
