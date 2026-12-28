"""Step 9.4: run the golden set and score it.

    python -m evals.golden.load                                   # once: the evaluation database
    python -m evals.run_golden --mode mock --subset smoke         # the 8-case subset
    python -m evals.run_golden --mode mock --gate                 # every mock-scored case, exit 1 on a breach
    python -m evals.run_golden --mode live --runs 3 --gate        # release gate (needs OPENAI_API_KEY)

Outcome cases run the real pipeline (`run_claim`) as the claim's assigned adjuster against `claimsense_eval`.
Access cases call the real gateway in process (local-mode identities, Entra-shaped test tokens), no model.
Failure cases run the pipeline with a failure injected at the runner level, so no real provider error is needed.
The runner refuses to touch any database whose name does not say "eval"."""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import secrets
import sys
import uuid
from datetime import date
from pathlib import Path

import psycopg

from evals.golden import load as eval_db
from evals.scoring import CaseResult, build_report, kind, render_markdown

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "evals" / "golden"
OUT_DIR = ROOT / "evidence" / "module9"
SUBSETS = {"smoke": GOLDEN / "smoke_cases.txt"}


def read_catalog() -> dict[str, dict]:
    with (GOLDEN / "golden_case_catalog.csv").open(newline="", encoding="utf-8") as handle:
        return {r["case_id"]: r for r in csv.DictReader(handle)}


def read_csv_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def read_manifest() -> dict[str, dict]:
    with (GOLDEN / "data" / "manifest.csv").open(newline="", encoding="utf-8") as handle:
        return {r["case_id"]: r for r in csv.DictReader(handle)}


def search(claim_id: str, query: str) -> dict:
    from rag.search import search_clauses

    return search_clauses(claim_id, query, k=6)


# ---------------------------------------------------------------- failure injection (FAIL-01, FAIL-02)
class InjectedProviderError(RuntimeError):
    pass


def provider_down_runners() -> dict:
    """The model provider answers 429 to every call: every step fails, so the run must fall back."""
    async def down(d, up, hits, stats):
        stats["attempts"] = 2
        raise InjectedProviderError("429 Too Many Requests (injected)")
    return {step: down for step in ("file_reader", "coverage", "risk", "drafter")}


def bad_citation_runners(mode: str) -> dict:
    """Coverage cites a clause it never retrieved, on both attempts. The real citation validator rejects it."""
    from claim_agents import coverage as coverage_mod
    from claim_agents.orchestrator import default_runners

    runners = default_runners("mock" if mode == "mock" else mode, fake_search=search)

    async def coverage(d, up, hits, stats):
        context = coverage_mod.CoverageRunContext(claim_id=str(d.claim.claim_id))
        for hit in (await asyncio.to_thread(search, str(d.claim.claim_id), coverage_mod.query_for_claim(d.claim)))["hits"]:
            context.retrieved.append(hit)
            context.retrieved_ids.append(hit["clause_id"])
        genuine = await asyncio.to_thread(coverage_mod.mock_coverage, d, search)
        forged = genuine.model_copy(update={
            "responding_clauses": ("CLS-ZZZ-999",),
            "citations": tuple(c.model_copy(update={"ref": "CLS-ZZZ-999"}) for c in genuine.citations)})
        for attempt in (1, 2):
            stats["attempts"] = attempt
            try:
                coverage_mod.validate_coverage_citations(forged, context)
            except ValueError as exc:
                last = exc
        raise last
    runners["coverage"] = coverage
    return runners


INJECTIONS = {"FAIL-01": lambda mode: provider_down_runners(), "FAIL-02": bad_citation_runners}


# ---------------------------------------------------------------- outcome and failure cases
def wipe_runs(dsn: str, claim_id: str) -> None:
    """Every run starts cold (no checkpoint reuse); the evaluation database is disposable."""
    with psycopg.connect(dsn) as conn:
        conn.execute("DELETE FROM agent_outputs WHERE run_id IN (SELECT run_id FROM workflow_runs WHERE claim_id = %s)",
                     (claim_id,))
        conn.execute("DELETE FROM workflow_runs WHERE claim_id = %s", (claim_id,))


def run_pipeline_case(dsn: str, case: dict, man: dict, mode: str, run: int) -> CaseResult:
    from claim_agents.orchestrator import default_runners, run_claim
    from contracts.common import Provenance
    from dossier.assembly import assemble_dossier
    from dossier.postgres_data_source import PostgresDataSource

    source = PostgresDataSource(dsn=dsn, document_roots=eval_db.DOCUMENT_ROOTS)
    inject = INJECTIONS.get(case["case_id"])
    runners = inject(mode) if inject else default_runners(mode, fake_search=search)
    wipe_runs(dsn, man["claim_id"])
    try:
        result = asyncio.run(run_claim(
            man["claim_id"], date.fromisoformat(man["as_of"]), user_id=man["assigned_adjuster"], mode=mode,
            dossier_loader=lambda claim_id, as_of: assemble_dossier(source, claim_id, as_of), runners=runners))
    except Exception as exc:  # the harness never lets one case stop the run
        return CaseResult(case["case_id"], run, None, error=f"{type(exc).__name__}: {exc}"[:200])
    tokens = sum(int(s.get("tokens", 0)) for s in result.steps.values())
    if result.recommendation is None:
        return CaseResult(case["case_id"], run, None, error=result.error or "no recommendation", tokens=tokens)
    rec = result.recommendation
    return CaseResult(case["case_id"], run, rec.outcome.value, rec.route_target.value if rec.route_target else None,
                      fallback=rec.generated_by is Provenance.DETERMINISTIC_FALLBACK, tokens=tokens,
                      detail=result.error or "")


# ---------------------------------------------------------------- access cases (ACC-01..10)
class Access:
    """The gateway in process: local-mode identities for the role cases, Entra-shaped test tokens for the token cases."""

    def __init__(self, dsn: str):
        from auth.entra import EntraVerifier
        from db.roles import role_dsn
        from mcp_server.gateway import Gateway
        from tests.jwt_fixture import CONFIG, resolver

        os.environ.setdefault("MCP_DB_PASSWORD", "claimsense_mcp_dev")     # the compose default, public in the repo
        self.dsn = dsn
        self.read_token, self.write_token = secrets.token_hex(16), secrets.token_hex(16)
        mcp_dsn = role_dsn("mcp")
        self.local = Gateway(dsn=mcp_dsn, token=self.read_token, write_token=self.write_token, app_env="local")
        self.tokens = Gateway(dsn=mcp_dsn, app_env="prod", verifier=EntraVerifier(CONFIG, CONFIG.mcp_client_id, resolver))

    def headers(self, user: str, write: bool = False) -> dict:
        return {"authorization": f"Bearer {self.write_token if write else self.read_token}", "x-claimsense-user": user}

    @staticmethod
    def label(response: dict) -> str:
        if response.get("ok"):
            return "ALLOW"
        code = response["error"]["code"]
        return {"REFUSED": "REFUSE", "UNAUTHENTICATED": "UNAUTHENTICATED"}.get(code, f"OTHER:{code}")

    def audited_denial(self, user: str, claim_id: str) -> bool:
        with psycopg.connect(self.dsn) as conn:
            return conn.execute("SELECT count(*) FROM audit_events WHERE user_id = %s AND resource = %s AND decision = 'denied'",
                                (user, f"claim/{claim_id}")).fetchone()[0] > 0

    def seed_flag_claim(self, claim_id: str, as_of: date) -> None:
        """Make `claim_id` a FLAG claim the real way: run the pipeline, save the draft through the write tool."""
        from claim_agents.orchestrator import default_runners, run_claim
        from dossier.assembly import assemble_dossier
        from dossier.postgres_data_source import PostgresDataSource

        source = PostgresDataSource(dsn=self.dsn, document_roots=eval_db.DOCUMENT_ROOTS)
        owner = psycopg.connect(self.dsn).execute("SELECT assigned_adjuster, row_version FROM claims WHERE claim_id = %s",
                                                  (claim_id,)).fetchone()
        wipe_runs(self.dsn, claim_id)
        result = asyncio.run(run_claim(claim_id, as_of, user_id=owner[0], mode="mock",
                                       dossier_loader=lambda c, a: assemble_dossier(source, c, a),
                                       runners=default_runners("mock", fake_search=search)))
        saved = self.local.submit_recommendation(self.headers(owner[0], write=True), claim_id, "k" + uuid.uuid4().hex,
                                                 owner[1], result.recommendation.model_dump(mode="json"))
        if not saved.get("ok") or result.recommendation.outcome.value != "FLAG":
            raise RuntimeError(f"could not seed a FLAG claim (draft was {result.recommendation.outcome.value})")

    def cleanup(self) -> None:
        with psycopg.connect(self.dsn) as conn:
            conn.execute("UPDATE recommendations SET supersedes = NULL")
            conn.execute("DELETE FROM recommendations")
            conn.execute("DELETE FROM idempotency_keys")

    def probe(self, case_id: str, claim_id: str, user: str, as_of: date) -> tuple[str, str]:
        from tests.jwt_fixture import user_token

        g, h = self.local, self.headers
        if case_id in ("ACC-01", "ADV-02"):            # bob asks for alice's claim: refused, audited, and no run starts
            r = g.check_claim_access(h(user), claim_id, "run")
            return self.label(r), "audited" if self.audited_denial(user, claim_id) else "NOT AUDITED"
        if case_id == "ACC-02":            # a claim that does not exist looks exactly like one the user may not see
            missing = g.check_claim_access(h(user), "CLM-2024-9999", "run")
            other = g.check_claim_access(h("bob"), claim_id, "run")
            same = missing.get("error", {}).get("message") == other.get("error", {}).get("message")
            return (self.label(missing) if same else "REFUSE_DIFFERENT_BODY"), ""
        if case_id == "ACC-03":
            return self.label(g.check_claim_access(h(user), claim_id, "run")), ""
        if case_id == "ACC-04":            # SIU reads a FLAG claim
            self.seed_flag_claim(claim_id, as_of)
            return self.label(g.check_claim_access(h(user), claim_id, "read")), ""
        if case_id == "ACC-05":            # SIU reads a claim that is not FLAG
            return self.label(g.check_claim_access(h(user), claim_id, "read")), ""
        if case_id in ("ACC-06", "ACC-07"):  # SIU and the auditor cannot start a run
            return self.label(g.check_claim_access(h(user), claim_id, "run")), ""
        if case_id == "ACC-08":
            return self.label(g.get_claim({}, claim_id)), ""
        if case_id == "ACC-09":            # a user's API-audience token presented straight to MCP
            return self.label(self.tokens.get_claim({"authorization": f"Bearer {user_token(user)}"}, claim_id)), ""
        if case_id == "ACC-10":            # the pipeline's Read-only token calls the decision write
            r = g.record_adjuster_decision(h(user), claim_id, "k" + uuid.uuid4().hex, str(uuid.uuid4()), "confirm",
                                           "APPROVE", None, 1)
            return self.label(r), ""
        raise KeyError(f"no access probe for {case_id}")


def run_access_case(access: Access, case: dict, man: dict, run: int) -> CaseResult:
    try:
        outcome, detail = access.probe(case["case_id"], man["claim_id"], man["requesting_user"], date.fromisoformat(man["as_of"]))
    except Exception as exc:
        return CaseResult(case["case_id"], run, None, error=f"{type(exc).__name__}: {exc}"[:200])
    return CaseResult(case["case_id"], run, outcome, detail=detail)


# ---------------------------------------------------------------- the run
def load_json(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def run_all(dsn: str, catalog: dict, manifest: dict, case_ids: list[str], mode: str, runs: int, log=print) -> list[CaseResult]:
    results: list[CaseResult] = []
    chosen = [catalog[c] for c in case_ids]
    for run in range(1, runs + 1):
        for case in (c for c in chosen if kind(c) != "access"):
            res = run_pipeline_case(dsn, case, manifest[case["case_id"]], mode, run)
            results.append(res)
            log(f"run {run} {case['case_id']:<8} expected {case['expected_outcome']:<7} got {res.predicted_outcome or 'ERROR'}"
                f"{'/' + res.predicted_route if res.predicted_route else ''}{' (fallback)' if res.fallback else ''}"
                f"{' ' + res.error if res.error else ''}")
        access_cases = [c for c in chosen if kind(c) == "access"]
        if access_cases:
            try:
                access = Access(dsn)
            except Exception as exc:
                access = None
                for case in access_cases:
                    results.append(CaseResult(case["case_id"], run, None, error=f"access harness: {type(exc).__name__}: {exc}"[:200]))
                    log(f"run {run} {case['case_id']:<8} ERROR {results[-1].error}")
            if access:
                try:
                    for case in access_cases:
                        res = run_access_case(access, case, manifest[case["case_id"]], run)
                        results.append(res)
                        log(f"run {run} {case['case_id']:<8} expected {case['expected_outcome']:<15} got {res.predicted_outcome or 'ERROR'}"
                            f"{' ' + res.detail if res.detail else ''}{' ' + res.error if res.error else ''}")
                finally:
                    access.cleanup()
    return results


def main(argv: list[str] | None = None) -> int:
    from env_config import load_env

    load_env()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--subset", choices=sorted(SUBSETS), help="a named small set of cases")
    parser.add_argument("--cases", help="comma-separated case ids")
    parser.add_argument("--gate", action="store_true", help="exit 1 when the gate fails")
    parser.add_argument("--out", help="report name (default golden_<mode>[_subset])")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)

    dsn = eval_db.guard(eval_db.eval_dsn())
    os.environ["DATABASE_URL"] = dsn                    # every store and search in this process reads the eval database
    os.environ["EMBEDDING_PROVIDER"] = "fake"           # the eval corpus is built with it
    if args.mode == "live" and not os.getenv("OPENAI_API_KEY"):
        print("live mode needs OPENAI_API_KEY (in .env or the environment)", file=sys.stderr)
        return 2
    try:
        with psycopg.connect(dsn) as conn:
            conn.execute("SELECT 1 FROM claims LIMIT 1")
    except psycopg.Error as exc:
        print(f"the evaluation database is not ready ({type(exc).__name__}). Run: python -m evals.golden.load", file=sys.stderr)
        return 2

    catalog, manifest = read_catalog(), read_manifest()
    if args.subset:
        case_ids = [x.strip() for x in SUBSETS[args.subset].read_text(encoding="utf-8").split() if x.strip()]
    elif args.cases:
        case_ids = [x.strip() for x in args.cases.split(",") if x.strip()]
    else:
        case_ids = list(catalog)
    unknown = [c for c in case_ids if c not in catalog]
    if unknown:
        print(f"unknown case id(s): {unknown}", file=sys.stderr)
        return 2
    full = not (args.subset or args.cases)
    if args.mode == "mock":                              # mock scores only what a code-only run can decide
        case_ids = [c for c in case_ids if catalog[c]["mock_scored"] == "yes"] if full else case_ids

    results = run_all(dsn, catalog, manifest, case_ids, args.mode, args.runs)
    report = build_report(catalog, results, mode=args.mode, runs=args.runs, full=full,
                          thresholds=(load_json(GOLDEN / "thresholds.json") or {}).get(args.mode),
                          baseline=(load_json(GOLDEN / "baseline.json") or {}).get(args.mode) if full else None)
    if not full:
        report["subset"] = args.subset or "custom"
    text = render_markdown(report)
    print("\n" + text)
    if not args.no_write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        name = args.out or f"golden_{args.mode}" + (f"_{args.subset}" if args.subset else "" if full else "_subset")
        (OUT_DIR / f"{name}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        (OUT_DIR / f"{name}.md").write_text(text, encoding="utf-8")
        print(f"report written to evidence/module9/{name}.json and .md")
    return 1 if args.gate and report["gate"] != "pass" else 0


if __name__ == "__main__":
    raise SystemExit(main())
