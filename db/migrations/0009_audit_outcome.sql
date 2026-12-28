-- Module 8: audit rows for decisions record the outcome and whether a decision went below the code floor.
ALTER TABLE audit_events ADD COLUMN outcome text;
ALTER TABLE audit_events ADD COLUMN below_floor boolean;
ALTER TABLE audit_events ADD CONSTRAINT audit_events_outcome_check
    CHECK (outcome IS NULL OR outcome IN ('APPROVE', 'FLAG', 'ROUTE', 'DENY'));
