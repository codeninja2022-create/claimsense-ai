"""Module 12.5 load test against the deployed stack. Needs people (three device-code sign-ins) and changes the stack.

    python -m scripts.load_test            # two-user check, then A (live), B (mock reads), C (mock 429 cap)

A: recommendation and read latency with the real model, 20 runs, 4 at a time.
B: read load, 1/2/5/10 users who think 2-5 s between reads (the target applies to these), then 5/10 users with no
   think time to find the maximum. Per-step times come from the API's Server-Timing header. The WAF limit is raised
   for this phase only. With --mixed, sam, alice and bob (three sign-ins) first read together, each their own
   claims, right after the API restarts, so each person's first read misses the token cache.
C: the 429 cap, with mock runs held open.
Whatever happens, the stack is left in live mode with the normal WAF limit. Results: evidence/module12/loadtest.*
(no tokens, addresses or account ids: the repository is public)."""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import os
import random
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import httpx

from scripts.smoke_deploy import AS_OF, ROOT, SignIn, checks, report, two_user

INFRA = ROOT / "infra"
OUT = ROOT / "evidence" / "module12"
CAP, WAF_DEFAULT, WAF_LOAD = 4, 2000, 20000
THINK_S = (2.0, 5.0)
SLO = {"run_median_s": 20, "run_p95_s": 40, "read_p95_s": 0.5, "error_rate": 0.01}


# ---------------- the arithmetic, kept separate so it is tested ----------------
def percentile(values: list[float], p: float) -> float | None:
    """Nearest rank: the smallest value with at least p% of the values at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def reads_summary(samples: list[tuple[float, int]]) -> dict:
    """samples: (seconds, status); status 0 = no response. 429 is not an error and its time is not a read time."""
    counted = [(s, code) for s, code in samples if code != 429]
    errors = sum(1 for _, code in counted if code == 0 or code >= 400)
    good = [s for s, code in counted if 0 < code < 400]
    return {"requests": len(samples), "errors": errors, "rate_limited": len(samples) - len(counted),
            "error_rate": round(errors / len(counted), 4) if counted else None,
            "p50_s": percentile(good, 50), "p95_s": percentile(good, 95)}


def reads_pass(summary: dict) -> bool:
    return (summary["p95_s"] is not None and summary["p95_s"] < SLO["read_p95_s"]
            and summary["error_rate"] is not None and summary["error_rate"] < SLO["error_rate"])


def runs_summary(runs: list[dict]) -> dict:
    done = [r["seconds"] for r in runs if r["status"] in ("succeeded", "fallback")]
    median, p95 = percentile(done, 50), percentile(done, 95)
    failed = sum(1 for r in runs if r["status"] not in ("succeeded", "fallback"))
    return {"runs": len(runs), "failed": failed, "fallback": sum(r["status"] == "fallback" for r in runs),
            "median_s": median, "p95_s": p95,
            "pass": bool(done) and len(runs) > 0 and failed == 0
            and median < SLO["run_median_s"] and p95 < SLO["run_p95_s"]}


def cap_verdict(statuses: list[int], retry_after: list[str | None]) -> bool:
    return (statuses.count(202) == CAP and statuses.count(429) == len(statuses) - CAP
            and all(retry_after[i] for i, code in enumerate(statuses) if code == 429))


def server_timing(value: str) -> dict[str, float]:
    """"obo;dur=12.5, total;dur=80" -> {"obo": 12.5, "total": 80.0}. Anything unreadable is skipped."""
    found = {}
    for part in value.split(","):
        name, _, duration = part.strip().partition(";dur=")
        try:
            found[name] = float(duration)
        except ValueError:
            pass
    return found


def steps_summary(rows: list[dict[str, float]]) -> dict:
    """p50 and p95 in milliseconds per step. "outside_api" is the client's time minus the API's own total."""
    names = dict.fromkeys(name for row in rows for name in row)
    return {name: {"p50_ms": round(percentile(values, 50)), "p95_ms": round(percentile(values, 95))}
            for name in names for values in [[row[name] for row in rows if name in row]]}


def require_user(http, headers, expected: str) -> None:
    """A browser can silently reuse another account's session. Stop before anything is changed or measured."""
    got = http.get("/me", headers=headers()).json().get("user_id")
    if got != expected:
        raise SystemExit(f"signed in as {got!r}, not {expected!r}: sign out or use a new private window, then rerun")


def signed_in(url: str, user: str, sign_in, attempts: int = 3):
    """Sign in as `user`, asking again if the browser handed over another account."""
    for attempt in range(1, attempts + 1):
        headers = sign_in(user)
        try:
            with httpx.Client(base_url=url, timeout=30) as http:
                require_user(http, headers, user)
            return headers
        except SystemExit as exc:
            if attempt == attempts:
                raise
            print(exc, flush=True)


# ---------------- requests ----------------
async def timed(http, samples: list, method: str, path: str, headers, steps: list | None = None) -> httpx.Response | None:
    started = time.perf_counter()
    try:
        response = await http.request(method, path, headers=headers())
    except httpx.HTTPError:
        samples.append((time.perf_counter() - started, 0))
        return None
    seconds = time.perf_counter() - started
    samples.append((seconds, response.status_code))
    if steps is not None and (timing := server_timing(response.headers.get("Server-Timing", ""))):
        if "total" in timing:
            timing["outside_api"] = max(0.0, seconds * 1000 - timing["total"])
        steps.append(timing)
    return response


def read_paths(claim: str) -> list[str]:
    return ["/claims", f"/claims/{claim}", f"/claims/{claim}/recommendation", "/review-queue"]


async def one_run(http, headers, claim: str, poll_seconds: float = 1) -> dict:
    result = {"claim": claim, "status": "error", "seconds": None}
    started = time.perf_counter()
    try:
        accepted = await http.post(f"/claims/{claim}/recommendation?as_of={AS_OF}", headers=headers())
        if accepted.status_code != 202:
            return {**result, "status": f"http_{accepted.status_code}"}
        run_id = accepted.json()["run_id"]
        while time.perf_counter() - started < 180:
            await asyncio.sleep(poll_seconds)
            run = (await http.get(f"/runs/{run_id}", headers=headers())).json()
            if run["status"] not in ("queued", "running"):
                break
        result.update(status=run["status"], seconds=round(time.perf_counter() - started, 1), error=run.get("error"))
        saved = (await http.get(f"/claims/{claim}/recommendation", headers=headers())).json()["recommendation"]
        if saved:
            payload = saved["payload"]
            result.update(outcome=payload["outcome"], generated_by=payload["generated_by"],
                          quotes_a_document='"source": "document"' in json.dumps(payload))   # a verbatim quote: S3 was read
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        result["error"] = type(exc).__name__
    return result


async def undecided(http, headers, claims: list[str]) -> list[str]:
    """A run on a claim with a recorded decision cannot save its draft, so those are left out."""
    open_claims = []
    for claim in claims:
        current = (await http.get(f"/claims/{claim}/recommendation", headers=headers())).json()
        if not current.get("decision"):
            open_claims.append(claim)
    return open_claims


async def phase_latency(http, headers, claims: list[str], total: int = 20, poll_seconds: float = 1) -> dict:
    queue: asyncio.Queue = asyncio.Queue()
    for claim in claims:
        queue.put_nowait(claim)
    runs, reads, done = [], [], asyncio.Event()

    async def worker():
        nonlocal total
        while total > 0:
            total -= 1
            claim = await queue.get()              # a claim is never in two workers at once
            runs.append(await one_run(http, headers, claim, poll_seconds))
            queue.put_nowait(claim)                # may repeat if fewer open claims than runs

    async def reader():
        while not done.is_set():
            await timed(http, reads, "GET", random.choice(read_paths(random.choice(claims))), headers)
            await asyncio.sleep(poll_seconds)

    side = asyncio.create_task(reader())
    await asyncio.gather(*(worker() for _ in range(CAP)))
    done.set()
    await side
    return {"runs": runs, "summary": runs_summary(runs), "reads": reads_summary(reads)}


async def read_level(http, headers, claims: list[str], users: int, seconds: float, think, people=None) -> dict:
    """`users` readers for `seconds`. think = (min, max) pause between reads, or None for back to back.
    people = [(name, headers, own claims)]: readers take turns being them, and each person's first read is kept."""
    samples, steps, first = [], [], {}
    who = people or [(None, headers, claims)]
    started = time.perf_counter()
    until = started + seconds

    async def user(number: int):
        name, mine, own = who[number % len(who)]
        if think:
            await asyncio.sleep(random.uniform(0, think[1]))    # do not all start on the same tick
        while time.perf_counter() < until:
            claimed = name is not None and name not in first
            if claimed:
                first[name] = {}                                # claimed now: only this request is their first
            response = await timed(http, samples, "GET", random.choice(read_paths(random.choice(own))), mine, steps)
            if claimed and response is not None:
                timing = server_timing(response.headers.get("Server-Timing", ""))
                first[name] = {"status": response.status_code, "obo_ms": timing.get("obo"),
                               "total_ms": timing.get("total")}
            if len(samples) > 50 and reads_summary(samples)["error_rate"] > 0.05:
                return                                          # stop hammering a failing stack
            if think:
                await asyncio.sleep(random.uniform(*think))

    await asyncio.gather(*(user(n) for n in range(users)))
    summary = reads_summary(samples)
    elapsed = time.perf_counter() - started
    summary["per_second"] = round(len(samples) / elapsed, 1)
    summary["stopped_early"] = time.perf_counter() < until      # the error stop: such a level proves nothing
    summary["error_statuses"] = dict(Counter(str(code) for _, code in samples if code != 429 and not 0 < code < 400))
    if think:                                                   # the target is for people, not for a flood
        summary["pass"] = reads_pass(summary) and not summary["stopped_early"]
    summary["steps"] = steps_summary(steps)
    if people:
        summary["first_reads"] = first
    return summary


async def phase_reads(http, headers, claims: list[str], levels=(1, 2, 5, 10), seconds: float = 180,
                      think=THINK_S, max_levels=(5, 10), max_seconds: float = 120, people=None) -> dict:
    results = {}
    if people:                                                  # first, while nobody's token is cached
        name = f"mixed_{len(people)}_users"
        results[name] = await read_level(http, headers, claims, len(people), seconds, think, people)
        print(f"  {name}: {results[name]}", flush=True)
    plan = [(f"{n}_users", n, seconds, think) for n in levels] + [(f"max_{n}_users", n, max_seconds, None)
                                                                 for n in max_levels]
    for name, users, duration, pause in plan:
        results[name] = await read_level(http, headers, claims, users, duration, pause)
        print(f"  {name}: {results[name]}", flush=True)
    return results


async def phase_cap(http, headers, claims: list[str], poll_seconds: float = 1) -> dict:
    async def start(claim):
        return await http.post(f"/claims/{claim}/recommendation?as_of={AS_OF}", headers=headers())

    burst = await asyncio.gather(*(start(c) for c in claims[:10]))
    statuses = [r.status_code for r in burst]
    accepted = {claims[i]: r.json()["run_id"] for i, r in enumerate(burst) if r.status_code == 202}
    repeat_same = False
    if accepted:
        claim, run_id = next(iter(accepted.items()))
        again = await start(claim)
        repeat_same = again.status_code == 202 and again.json()["run_id"] == run_id
    for run_id in accepted.values():
        for _ in range(180):
            if (await http.get(f"/runs/{run_id}", headers=headers())).json()["status"] not in ("queued", "running"):
                break
            await asyncio.sleep(poll_seconds)
    after = (await start(claims[10])).status_code
    ok = cap_verdict(statuses, [r.headers.get("Retry-After") for r in burst])
    return {"burst": {"202": statuses.count(202), "429": statuses.count(429), "other": len(statuses)
                      - statuses.count(202) - statuses.count(429)},
            "repeat_returns_same_run": repeat_same, "accepted_after_drain": after == 202,
            "pass": ok and repeat_same and after == 202}


# ---------------- switching the stack (Terraform, then restart the API on the newest task definition) ----------------
def settings(mode: str, delay: int = 0, waf: int = WAF_DEFAULT) -> str:
    return ("services_enabled        = true\n"
            f'recommendation_mode     = "{mode}"\n'
            f"mock_run_delay_seconds  = {delay}\n"
            f"waf_limit_per_5_minutes = {waf}\n")


def switch(mode: str, delay: int = 0, waf: int = WAF_DEFAULT, profile: str = "personal") -> None:
    print(f"switching: mode={mode} delay={delay} waf={waf}", flush=True)
    (INFRA / "run.auto.tfvars").write_text(settings(mode, delay, waf), encoding="utf-8")
    terraform = os.getenv("TERRAFORM", "terraform")
    aws = ["aws", "ecs", "--profile", profile, "--region", "us-east-2"]
    for command in ([terraform, f"-chdir={INFRA}", "apply", "-auto-approve", "-no-color"],
                    [*aws, "update-service", "--cluster", "claimsense", "--service", "api",
                     "--task-definition", "claimsense-api"],
                    [*aws, "wait", "services-stable", "--cluster", "claimsense", "--services", "api"]):
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    time.sleep(60)                                  # the WAF change and the old task's drain settle


def markdown(found: dict) -> str:
    lines = [f"# Load test on the deployed stack ({found['when']})", "",
             "Targets: run median < 20 s and p95 < 40 s (live); reads p95 < 500 ms; errors < 1%; cap of 4 holds.", ""]
    if "latency" in found:
        a = found["latency"]
        lines += ["## A. Live latency, 4 at a time", f"Runs: {a['summary']}", f"Reads alongside: {a['reads']}",
                  "20 runs make p95 the 19th value: treat it as rough. Timed to the first 1 s poll that shows the result.",
                  "", "| claim | status | seconds | outcome | generated by | quotes a document |", "|---|---|---|---|---|---|"]
        lines += [f"| {r['claim']} | {r['status']} | {r['seconds']} | {r.get('outcome')} | {r.get('generated_by')} | "
                  f"{r.get('quotes_a_document')} |" for r in a["runs"]]
    if "reads" in found:
        lines += ["", "## B. Reads (mock)", f"`N_users`: {THINK_S[0]:g}-{THINK_S[1]:g} s think time. `max_N_users`: "
                  "none, to find the maximum.", "", "| level | reads | errors | p50 s | p95 s | per s | pass |",
                  "|---|---|---|---|---|---|---|"]
        lines[-2:-2] = [f"Errors by status: {k}: {v['error_statuses']}{' (stopped early)' if v['stopped_early'] else ''}"
                        for k, v in found["reads"].items() if v.get("error_statuses")]
        lines += [f"| {k} | {v['requests']} | {v['errors']} | {v['p50_s']} | {v['p95_s']} | {v['per_second']} | "
                  f"{v.get('pass', 'n/a')} |" for k, v in found["reads"].items()]
        lines += ["", "Milliseconds per step, p50 / p95:", "", "| level | step | p50 | p95 |", "|---|---|---|---|"]
        lines += [f"| {k} | {name} | {ms['p50_ms']} | {ms['p95_ms']} |" for k, v in found["reads"].items()
                  for name, ms in v.get("steps", {}).items()]
        for level, v in found["reads"].items():
            if "first_reads" in v:
                lines += ["", f"First read per person in `{level}` (token not cached yet):", "",
                          "| person | status | token exchange ms | whole read in the API ms |", "|---|---|---|---|"]
                lines += [f"| {name} | {r.get('status')} | {r.get('obo_ms')} | {r.get('total_ms')} |"
                          for name, r in v["first_reads"].items()]
    if "cap" in found:
        lines += ["", "## C. 429 cap (mock, runs held 15 s)", f"{found['cap']}"]
    return "\n".join(lines) + "\n"


async def run_phases(url: str, headers, found: dict, phases: str, mode_switch=switch, people=None) -> None:
    claims = [r["claim_id"] for r in csv.DictReader(
        (ROOT / "data" / "fixtures" / "claimsense_claims.csv").open(encoding="utf-8"))]
    async with httpx.AsyncClient(base_url=url, timeout=30, limits=httpx.Limits(max_connections=20)) as http:
        if "a" in phases:
            mode_switch("live")
            found["latency"] = await phase_latency(http, headers, await undecided(http, headers, claims))
            print("A:", found["latency"]["summary"], found["latency"]["reads"], flush=True)
        if "b" in phases:
            mode_switch("mock", 0, WAF_LOAD)
            found["reads"] = await phase_reads(http, headers, claims, people=people)
        if "c" in phases:
            mode_switch("mock", 15)
            found["cap"] = await phase_cap(http, headers, await undecided(http, headers, claims))
            print("C:", found["cap"], flush=True)


def main() -> int:
    from env_config import load_env
    from scripts.deploy import outputs

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--phases", default="abc", help="which of a, b, c to run")
    parser.add_argument("--skip-two-user", action="store_true")
    parser.add_argument("--name", default="loadtest", help="result file name")
    parser.add_argument("--mixed", action="store_true", help="phase B also runs sam, alice and bob together")
    args = parser.parse_args()
    load_env()
    out = outputs()
    url = out["url"]
    sam = signed_in(url, "sam", SignIn)
    people = None
    if args.mixed:
        rows = list(csv.DictReader((ROOT / "data" / "fixtures" / "claimsense_claims.csv").open(encoding="utf-8")))
        people = [("sam", sam, [r["claim_id"] for r in rows])] + [
            (user, signed_in(url, user, SignIn), [r["claim_id"] for r in rows if r["assigned_adjuster"] == user])
            for user in ("alice", "bob")]
    found: dict = {"when": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    try:
        if not args.skip_two_user:
            alice, bob = SignIn("alice"), SignIn("bob")
            with httpx.Client(base_url=url, timeout=30) as http:
                require_user(http, alice, "alice")
                require_user(http, bob, "bob")
                results = checks(url, out["alb_dns"]) + two_user(http, alice, bob)
            report(results)
            found["two_user"] = [{"check": n, "pass": ok, "detail": d} for n, ok, d in results]
            (OUT / "two_user_aws.json").write_text(json.dumps(found["two_user"], indent=1) + "\n", encoding="utf-8")
        asyncio.run(run_phases(url, sam, found, args.phases, people=people))
    finally:
        switch("live")                              # the agreed end state, also after a failure
        (OUT / f"{args.name}.json").write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
        (OUT / f"{args.name}.md").write_text(markdown(found), encoding="utf-8")
    print("stack left in live mode; results in evidence/module12/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
