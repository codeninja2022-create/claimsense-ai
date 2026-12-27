-- Module 7: Entra ID identity, audit at both ends, abandoned runs.

-- users are mapped to the identity provider by the token's `oid` claim (Entra object id).
ALTER TABLE users RENAME COLUMN cognito_sub TO idp_oid;
COMMENT ON COLUMN users.idp_oid IS 'Entra ID object id (oid claim). Loaded from a gitignored local file, never committed.';

-- A stuck run is abandoned by the sweep (no user token) and taken over by the next authorised request.
ALTER TABLE workflow_runs DROP CONSTRAINT workflow_runs_status_check;
ALTER TABLE workflow_runs ADD CONSTRAINT workflow_runs_status_check
    CHECK (status IN ('running', 'succeeded', 'fallback', 'abandoned'));

-- Audit rows come from the API as well as from MCP. `actor` is the acting service (the token's azp).
ALTER TABLE audit_events ADD COLUMN source text NOT NULL DEFAULT 'mcp';
ALTER TABLE audit_events ADD CONSTRAINT audit_events_source_check CHECK (source IN ('api', 'mcp'));
ALTER TABLE audit_events ADD COLUMN actor text;

-- The API writes its own allow/deny rows (INSERT only; the table stays append-only).
GRANT INSERT ON audit_events TO claimsense_app;
