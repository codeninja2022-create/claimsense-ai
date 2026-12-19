# Synthetic data shapes

The shapes are defined in `contracts/records.py`. The fixtures are in `data/fixtures/`. To validate and profile them:

```bash
python -m scripts.validate_fixtures      # exits 0; prints per-claim computed facts + contradictions
```

Current result: 15 policies, 20 claims and 74 documents, with every row valid. Cross-file checks pass: foreign keys, denormalised vehicle/ACV equal to the policy, no upload before the incident, no duplicate IDs.

## Entities and relationships
```
PolicyRecord 1 ──< ClaimRecord 1 ──< DocumentRecord 1 ── 0..1 DocumentText
     │                                                     (OCR pages; generated in M3)
     └── policy_form ──< PolicyClause   (retrieval corpus; ~30 clauses written in M3)
```

| Shape | Key | Fields (type) | Notes |
|---|---|---|---|
| `PolicyRecord` | `policy_id` `POL-TXA-\d{5}` | holder names (synthetic), VIN (17, no I/O/Q), year/make/model, `vehicle_acv_usd` (Decimal), `coverage_type` enum, `collision_coverage`/`comprehensive_coverage` (bool), deductibles (Decimal or None when "N/A"), `liability_limit` `"\d+/\d+"`, `medpay_limit_usd`, `policy_status` enum, `policy_start`/`policy_end` (date) | `policy_status` is a stored label and may be stale. In-force status is computed |
| `ClaimRecord` | `claim_id` `CLM-\d{4}-\d{4}` | policy FK, denormalised vehicle + ACV, `incident_date`, `incident_type` (free label), `incident_description` and `damage_description` (narrative), `repair_estimate_usd`, `injuries_reported`/`police_report_filed` (bool), `assigned_adjuster`, `prior_claims_12mo`, `fraud_risk_score` [0,1], `claim_status` enum, `created_at` | Three fields are **legacy signals, not ground truth**: `claim_status`, `fraud_risk_score`, `prior_claims_12mo` |
| `ClaimHistoryItem` | `claim_id` | date, type, ≤200-char damage summary, repair estimate | A deliberately minimal projection (leakage control) |
| `DocumentRecord` | `document_id` `DOC-\d{5}` | claim FK, `document_type` enum (7 types), description, `upload_date`, `page_count`, `ocr_status` enum, `uploaded_by` | Metadata only in the fixtures |
| `DocumentText` | `document_id` | `pages[]` (len = page_count), `content_sha256`, `extracted_at` | **Untrusted.** Generated synthetically in M3, including planted injection strings for R3 |
| `PolicyClause` | `clause_id` `CLS-[A-Z]{3}-\d{3}` | `policy_form`, section, title, `kind` (insuring agreement, exclusion, condition, definition, limit), `coverage_lines`, `text`, `effective_from`, `superseded_by` | One clause, one retrieval chunk. Prefixes: PER (period), COL, CMP, LIA, MED, EXC, CND |

## What the fixtures already contain (eval seeds)
Code computed these. No judgment was involved.

| Pattern | Claims | Expected handling |
|---|---|---|
| Loss outside the policy term | 2530 (395 days after expiry; legacy status Approved), **2822 (3 days after term end; policy label still "Active")** | DENY, citing the policy-period clause. R1 blocks APPROVE |
| First-party loss on liability-only policy | 2019 hail, 2238 deer, 3114 garage fire | DENY, citing the coverage-part wording |
| Liability-only with injuries, multi-vehicle | 2676 | ROUTE to liability / bodily injury desk (third-party exposure) |
| Over the total-loss threshold (≥ 0.75 of ACV) | 1946 (1.27), 3187 (0.92), 2457 (0.84), 3114 (0.84) | ROUTE to total loss desk, unless a DENY or FLAG takes precedence |
| Same VIN claims again after a total loss | 3041 (7 days after 1946), 2092 (28 days after 3187) | FLAG: a vehicle with a bent frame should not be in a fender-bender a week later |
| Same vehicle, back-to-back | 1873 (2:14 AM single-vehicle loss, unwitnessed) on the day the carjacked BMW from 2968 was recovered | FLAG |
| Medical report on file, `injuries_reported=No` | 1873, 2092, 2238, 2311 | A contradiction for the File Reader to weigh |
| `police_report_filed=Yes`, no police report on file | 2238, 2384, 2457, 2530, 2749, 2822, 2968, 3041, 3114, 3187 | Documents outstanding. ROUTE only if nothing else decides the claim |
| Legacy `prior_claims_12mo` disagrees with history | 1800, 1873, 2019, 2092, 3041 | Computed value wins. Legacy value shown for transparency |
| Theft with no police report | 2603 (legacy score 0.78) | FLAG or documents outstanding; tests the "score is not a rule" principle |

**Gaps to fill in M3** (fixtures for the 150-case suite): DocumentText for all 74 documents; about 30 PolicyClauses on form `TXA-PAP-01`; a second adjuster on the same claim for the two-user test (the fixtures have 5 adjusters, alice to eve, one per claim); a `Cancelled` policy; `Failed` OCR; a VIN reused across two policies; and claims written to defeat a rule table (high score but consistent, low score but contradictory).
