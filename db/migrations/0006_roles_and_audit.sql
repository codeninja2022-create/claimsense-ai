-- Module 6: database roles (no passwords here; `python -m scripts.set_role_passwords` sets them),
-- the append-only audit table, and who triggered a workflow run.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'claimsense_mcp') THEN
        CREATE ROLE claimsense_mcp LOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'claimsense_app') THEN
        CREATE ROLE claimsense_app LOGIN;
    END IF;
END
$$;

ALTER TABLE workflow_runs ADD COLUMN triggered_by text REFERENCES users(user_id);
COMMENT ON COLUMN workflow_runs.triggered_by IS 'User the run acts for; the startup sweep resumes as this user';

CREATE TABLE audit_events (
    event_id uuid PRIMARY KEY,
    request_id uuid NOT NULL,
    run_id uuid,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    user_id text NOT NULL,
    roles text[] NOT NULL DEFAULT '{}',
    action text NOT NULL,
    resource text NOT NULL,
    decision text NOT NULL,
    reason text NOT NULL,
    latency_ms integer,
    CONSTRAINT audit_events_action_check CHECK (action ~ '^[a-z_]+\.[a-z_]+$'),
    CONSTRAINT audit_events_decision_check CHECK (decision IN ('granted', 'denied'))
);
COMMENT ON TABLE audit_events IS 'Append-only. Never holds claim narrative, document text or holder names.';
CREATE INDEX audit_events_request_idx ON audit_events (request_id);
CREATE INDEX audit_events_user_time_idx ON audit_events (user_id, occurred_at);

CREATE FUNCTION audit_events_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_events_no_update_delete BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION audit_events_append_only();
CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION audit_events_append_only();

-- The MCP server is the only holder of client-system data access.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM claimsense_mcp, claimsense_app;
GRANT SELECT ON claims, policies, vehicles, policy_forms, documents, users, policy_clauses, embedding_meta
    TO claimsense_mcp;
GRANT INSERT ON audit_events TO claimsense_mcp;

-- The application (orchestrator, API) sees only its own workflow tables.
GRANT SELECT, INSERT, UPDATE ON workflow_runs, agent_outputs TO claimsense_app;
GRANT SELECT ON users TO claimsense_app;
