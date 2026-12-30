-- D-021: when the AI agents are unavailable, a DENY, FLAG or specific ROUTE the code floor already sets is returned
-- with generated_by = 'code'. Both stored copies of generated_by accept the new value.
ALTER TABLE workflow_runs DROP CONSTRAINT workflow_runs_generated_by_check;
ALTER TABLE workflow_runs ADD CONSTRAINT workflow_runs_generated_by_check CHECK (generated_by IN ('model', 'deterministic_fallback', 'code'));
ALTER TABLE recommendations DROP CONSTRAINT recommendations_generated_by_check;
ALTER TABLE recommendations ADD CONSTRAINT recommendations_generated_by_check CHECK (generated_by IN ('model', 'deterministic_fallback', 'code'));
