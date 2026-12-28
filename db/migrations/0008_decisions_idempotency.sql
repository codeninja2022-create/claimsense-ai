-- Module 8: saved recommendations, immutable adjuster decisions, document requests, durable idempotency.

-- New status for a confirmed ROUTE / documents_outstanding decision. Legacy CSV values stay valid.
ALTER TABLE claims DROP CONSTRAINT claims_status_check;
ALTER TABLE claims ADD CONSTRAINT claims_status_check CHECK (
    claim_status IN ('Pending Review', 'Under Investigation', 'Escalated', 'Approved', 'Denied', 'Pending Documents'));

CREATE TABLE recommendations (
    recommendation_id uuid PRIMARY KEY,
    claim_id text NOT NULL REFERENCES claims(claim_id),
    run_id uuid NOT NULL,
    payload jsonb NOT NULL,                          -- the full Recommendation (facts, judgments, partial outputs)
    outcome text NOT NULL,
    route_target text,
    generated_by text NOT NULL,
    status text NOT NULL DEFAULT 'current',
    supersedes uuid REFERENCES recommendations(recommendation_id),
    submitted_by text NOT NULL REFERENCES users(user_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT recommendations_claim_run_key UNIQUE (claim_id, run_id),
    CONSTRAINT recommendations_status_check CHECK (status IN ('current', 'superseded')),
    CONSTRAINT recommendations_outcome_check CHECK (outcome IN ('APPROVE', 'FLAG', 'ROUTE', 'DENY')),
    CONSTRAINT recommendations_generated_by_check CHECK (generated_by IN ('model', 'deterministic_fallback'))
);
CREATE UNIQUE INDEX recommendations_one_current_per_claim ON recommendations (claim_id) WHERE status = 'current';
COMMENT ON TABLE recommendations IS 'Drafts. Saving one never changes claims.claim_status.';

-- One decision per recommendation; rows can never be changed or removed.
CREATE TABLE adjuster_decisions (
    decision_id uuid PRIMARY KEY,
    claim_id text NOT NULL REFERENCES claims(claim_id),
    recommendation_id uuid NOT NULL UNIQUE REFERENCES recommendations(recommendation_id),
    adjuster_id text NOT NULL REFERENCES users(user_id),
    action text NOT NULL,
    final_outcome text NOT NULL,
    route_target text,
    note text,
    override_category text,
    agent_at_fault text,
    below_floor boolean NOT NULL DEFAULT false,
    payout jsonb,                                    -- computed by code, only when final_outcome = APPROVE
    claim_version_before bigint NOT NULL,
    claim_version_after bigint NOT NULL,
    new_claim_status text NOT NULL,
    decided_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT decisions_action_check CHECK (action IN ('confirm', 'override')),
    CONSTRAINT decisions_outcome_check CHECK (final_outcome IN ('APPROVE', 'FLAG', 'ROUTE', 'DENY')),
    CONSTRAINT decisions_route_iff_route CHECK ((final_outcome = 'ROUTE') = (route_target IS NOT NULL)),
    CONSTRAINT decisions_category_check CHECK (
        override_category IS NULL OR override_category IN
        ('missed_fraud_signal', 'wrong_coverage', 'documents_insufficient', 'other')),
    CONSTRAINT decisions_agent_check CHECK (
        agent_at_fault IS NULL OR agent_at_fault IN ('file_reader', 'coverage', 'risk', 'drafter', 'none')),
    CONSTRAINT decisions_override_needs_reason CHECK (
        action = 'confirm' OR (override_category IS NOT NULL AND note IS NOT NULL AND length(note) >= 30)),
    CONSTRAINT decisions_version_check CHECK (claim_version_after = claim_version_before + 1)
);

CREATE FUNCTION immutable_rows() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is immutable', TG_TABLE_NAME;
END
$$ LANGUAGE plpgsql;
CREATE TRIGGER adjuster_decisions_no_update_delete BEFORE UPDATE OR DELETE ON adjuster_decisions
    FOR EACH ROW EXECUTE FUNCTION immutable_rows();
CREATE TRIGGER adjuster_decisions_no_truncate BEFORE TRUNCATE ON adjuster_decisions
    FOR EACH STATEMENT EXECUTE FUNCTION immutable_rows();

-- Draft requests for documents the code lists as missing. ClaimSense never contacts a claimant.
CREATE TABLE document_requests (
    request_id uuid PRIMARY KEY,
    claim_id text NOT NULL REFERENCES claims(claim_id),
    document_type text NOT NULL,
    state text NOT NULL DEFAULT 'draft',
    requested_by text NOT NULL REFERENCES users(user_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT document_requests_state_check CHECK (state IN ('draft', 'released', 'fulfilled', 'cancelled'))
);
CREATE UNIQUE INDEX document_requests_one_open_per_type
    ON document_requests (claim_id, document_type) WHERE state IN ('draft', 'released');

-- Durable idempotency (rules W1-W7, docs/05_CONTRACTS.md). A DynamoDB swap is a Module 12 item.
CREATE TABLE idempotency_keys (
    user_id text NOT NULL,
    operation text NOT NULL,
    key text NOT NULL,
    body_hash text NOT NULL,
    state text NOT NULL,
    response jsonb,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, operation, key),
    CONSTRAINT idempotency_state_check CHECK (state IN ('in_flight', 'done'))
);

-- Only the MCP server writes, and only these columns and tables. The app role gets nothing here.
GRANT UPDATE (claim_status, row_version) ON claims TO claimsense_mcp;
GRANT SELECT, INSERT ON recommendations TO claimsense_mcp;
GRANT UPDATE (status) ON recommendations TO claimsense_mcp;
GRANT SELECT, INSERT ON adjuster_decisions TO claimsense_mcp;
GRANT SELECT, INSERT ON document_requests TO claimsense_mcp;
GRANT UPDATE (state) ON document_requests TO claimsense_mcp;
GRANT SELECT, INSERT, UPDATE, DELETE ON idempotency_keys TO claimsense_mcp;
