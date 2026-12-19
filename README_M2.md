# Milestone 2: SoW, pricing, architecture

| # | Deliverable | Where |
|---|---|---|
| 1 | Statement of work (2 pages) | `docs/01_SOW.md` |
| 2 | Architecture diagram, every flow labelled, boundary marked | `docs/architecture.svg` (+ `.png`), notes in `docs/02_ARCHITECTURE.md` |
| 3 | Pricing model with assumptions | `docs/03_PRICING.md` |
| 4 | Risk register (5 risks) | `docs/04_RISK_REGISTER.md` |
| 5 | Typed contracts for CMS, PAS, DMS, with idempotency rules | `contracts/*.py`, `schemas/`, `docs/05_CONTRACTS.md` |
| 6 | Synthetic data shapes for claims, policies, documents | `contracts/records.py`, `data/fixtures/`, `docs/06_DATA_SHAPES.md` |
| 7 | Cloud account provisioned | `docs/evidence/aws_account_console.png` (console, own account, us-east-2) |
| – | New DECISIONS.md entries | `docs/DECISIONS_M2.md` |

```bash
pip install "pydantic>=2.7" pytest
python -m scripts.validate_fixtures     # fixtures parse + cross-file checks + computed facts
python -m scripts.export_schemas        # regenerate schemas/
python -m scripts.draw_architecture     # regenerate docs/architecture.svg
python -m pytest -q                     # idempotency rules
```
