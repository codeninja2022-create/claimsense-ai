-- Module 5: one row per pipeline run, one row per agent step (the checkpoint).
CREATE TABLE workflow_runs (
    run_id uuid PRIMARY KEY,
    claim_id text NOT NULL REFERENCES claims(claim_id),
    as_of date NOT NULL,
    mode text NOT NULL,
    status text NOT NULL,
    dossier_hash text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    heartbeat_at timestamptz NOT NULL DEFAULT now(),
    deadline_at timestamptz NOT NULL,
    finished_at timestamptz,
    generated_by text,
    recommendation jsonb,
    error text,
    CONSTRAINT workflow_runs_status_check CHECK (status IN ('running', 'succeeded', 'fallback')),
    CONSTRAINT workflow_runs_mode_check CHECK (mode IN ('mock', 'live')),
    CONSTRAINT workflow_runs_generated_by_check CHECK (generated_by IN ('model', 'deterministic_fallback'))
);

-- At most one running run per claim; a second trigger resumes or is told to wait.
CREATE UNIQUE INDEX workflow_runs_one_running_per_claim
    ON workflow_runs (claim_id) WHERE status = 'running';

CREATE TABLE agent_outputs (
    run_id uuid NOT NULL REFERENCES workflow_runs(run_id),
    step text NOT NULL,
    status text NOT NULL,
    -- sha256 of dossier + step + prompt version + model name (+ upstream outputs for the drafter):
    -- a saved step is reused only when this still matches.
    input_hash text NOT NULL,
    prompt_version text NOT NULL,
    model text NOT NULL,
    output jsonb,
    attempts integer NOT NULL DEFAULT 1,
    tokens integer NOT NULL DEFAULT 0,
    latency_ms integer NOT NULL DEFAULT 0,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, step),
    CONSTRAINT agent_outputs_step_check CHECK (step IN ('file_reader', 'coverage', 'risk', 'drafter')),
    CONSTRAINT agent_outputs_status_check CHECK (status IN ('ok', 'failed'))
);
