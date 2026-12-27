"""Run and checkpoint storage (migration 0005). Plain SQL; the orchestrator owns the logic."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import psycopg

from db.migrate import database_dsn


class RunBusy(Exception):
    """Another run for this claim is still alive (its heartbeat is fresh)."""


class RunNotResumable(Exception):
    pass


@dataclass(frozen=True)
class SavedStep:
    status: str
    input_hash: str
    output: dict | None
    attempts: int
    tokens: int
    error: str | None


class WorkflowStore:
    def __init__(self, dsn: str | None = None):
        self.dsn = dsn or database_dsn()

    def begin(self, claim_id, as_of, dossier_hash, mode, timeout_s, stuck_after_s, resume_run_id=None, triggered_by=None, run_id=None):
        """Start a run, take over a stuck one, or resume a named one. Returns (run_id, resumed).
        `run_id` is the id the caller already used for its dossier reads (a new run keeps it)."""
        with psycopg.connect(self.dsn) as conn, conn.transaction():
            cur = conn.cursor()
            if resume_run_id:
                cur.execute(
                    "SELECT claim_id, status, extract(epoch FROM now() - heartbeat_at) "
                    "FROM workflow_runs WHERE run_id = %s FOR UPDATE", (resume_run_id,))
                row = cur.fetchone()
                if row is None or row[0] != claim_id:
                    raise RunNotResumable(f"no run {resume_run_id} for {claim_id}")
                if row[1] == "succeeded" or (row[1] == "running" and row[2] <= stuck_after_s):
                    raise RunNotResumable(f"run {resume_run_id} is {row[1]} and not stuck")
                self._revive(cur, resume_run_id, as_of, dossier_hash, timeout_s, triggered_by)
                return resume_run_id, True
            cur.execute(
                "SELECT run_id, extract(epoch FROM now() - heartbeat_at) FROM workflow_runs "
                "WHERE claim_id = %s AND status = 'running' FOR UPDATE", (claim_id,))
            row = cur.fetchone()
            if row is not None:
                if row[1] <= stuck_after_s:
                    raise RunBusy(f"claim {claim_id} has a live run {row[0]}")
                self._revive(cur, str(row[0]), as_of, dossier_hash, timeout_s, triggered_by)
                return str(row[0]), True
            # An abandoned run (marked by the sweep) is taken over by the next authorised request.
            cur.execute(
                "SELECT run_id FROM workflow_runs WHERE claim_id = %s AND status = 'abandoned' "
                "ORDER BY started_at DESC LIMIT 1 FOR UPDATE", (claim_id,))
            row = cur.fetchone()
            if row is not None:
                self._revive(cur, str(row[0]), as_of, dossier_hash, timeout_s, triggered_by)
                return str(row[0]), True
            run_id = run_id or str(uuid.uuid4())
            try:
                cur.execute(
                    "INSERT INTO workflow_runs (run_id, claim_id, as_of, mode, status, dossier_hash, deadline_at, triggered_by) "
                    "VALUES (%s, %s, %s, %s, 'running', %s, now() + make_interval(secs => %s), %s)",
                    (run_id, claim_id, as_of, mode, dossier_hash, timeout_s, triggered_by))
            except psycopg.errors.UniqueViolation as exc:
                raise RunBusy(f"claim {claim_id} has a live run") from exc
            return run_id, False

    @staticmethod
    def _revive(cur, run_id, as_of, dossier_hash, timeout_s, triggered_by=None):
        cur.execute(
            "UPDATE workflow_runs SET status = 'running', as_of = %s, dossier_hash = %s, heartbeat_at = now(), "
            "deadline_at = now() + make_interval(secs => %s), finished_at = NULL, error = NULL, "
            "triggered_by = COALESCE(%s, triggered_by) WHERE run_id = %s",
            (as_of, dossier_hash, timeout_s, triggered_by, run_id))

    def heartbeat(self, run_id):
        with psycopg.connect(self.dsn) as conn:
            conn.execute("UPDATE workflow_runs SET heartbeat_at = now() WHERE run_id = %s", (run_id,))

    def get_step(self, run_id, step) -> SavedStep | None:
        with psycopg.connect(self.dsn) as conn:
            row = conn.execute(
                "SELECT status, input_hash, output, attempts, tokens, error FROM agent_outputs "
                "WHERE run_id = %s AND step = %s", (run_id, step)).fetchone()
        return SavedStep(*row) if row else None

    def save_step(self, run_id, step, *, status, input_hash, prompt_version, model, output,
                  attempts, tokens, latency_ms, error=None):
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                "INSERT INTO agent_outputs (run_id, step, status, input_hash, prompt_version, model, output, "
                "attempts, tokens, latency_ms, error) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (run_id, step) DO UPDATE SET status = EXCLUDED.status, "
                "input_hash = EXCLUDED.input_hash, prompt_version = EXCLUDED.prompt_version, "
                "model = EXCLUDED.model, output = EXCLUDED.output, attempts = EXCLUDED.attempts, "
                "tokens = EXCLUDED.tokens, latency_ms = EXCLUDED.latency_ms, error = EXCLUDED.error, "
                "created_at = now()",
                (run_id, step, status, input_hash, prompt_version, model,
                 json.dumps(output) if output is not None else None, attempts, tokens, latency_ms, error))

    def finish(self, run_id, status, generated_by, recommendation: dict, error=None):
        with psycopg.connect(self.dsn) as conn:
            conn.execute(
                "UPDATE workflow_runs SET status = %s, generated_by = %s, recommendation = %s, error = %s, "
                "finished_at = now(), heartbeat_at = now() WHERE run_id = %s",
                (status, generated_by, json.dumps(recommendation), error, run_id))

    def get_run(self, run_id) -> dict | None:
        with psycopg.connect(self.dsn) as conn:
            row = conn.execute(
                "SELECT claim_id, as_of, mode, status, generated_by, recommendation, error, triggered_by "
                "FROM workflow_runs WHERE run_id = %s", (run_id,)).fetchone()
        keys = ("claim_id", "as_of", "mode", "status", "generated_by", "recommendation", "error", "triggered_by")
        return dict(zip(keys, row)) if row else None

    def abandon_stuck(self, stuck_after_s) -> list[tuple[str, str]]:
        """Mark runs with a stale heartbeat abandoned. No agent runs: the sweep holds no user token."""
        with psycopg.connect(self.dsn) as conn:
            rows = conn.execute(
                "UPDATE workflow_runs SET status = 'abandoned', error = 'abandoned: no heartbeat' "
                "WHERE status = 'running' AND now() - heartbeat_at > make_interval(secs => %s) "
                "RETURNING run_id, claim_id", (stuck_after_s,)).fetchall()
        return [(str(r[0]), r[1]) for r in rows]

    def stuck_runs(self, stuck_after_s) -> list[tuple[str, str]]:
        with psycopg.connect(self.dsn) as conn:
            rows = conn.execute(
                "SELECT run_id, claim_id FROM workflow_runs WHERE status = 'running' "
                "AND now() - heartbeat_at > make_interval(secs => %s)", (stuck_after_s,)).fetchall()
        return [(str(r[0]), r[1]) for r in rows]
