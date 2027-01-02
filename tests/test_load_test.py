"""Module 12.5: the pass/fail arithmetic, the two-user check and the load phases, against fake servers."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from scripts import load_test as lt
from scripts import smoke_deploy


def test_percentile_is_nearest_rank():
    values = list(range(1, 21))
    assert (lt.percentile(values, 50), lt.percentile(values, 95), lt.percentile([7], 95)) == (10, 19, 7)
    assert lt.percentile([], 95) is None


def test_reads_count_failures_but_not_rate_limits():
    summary = lt.reads_summary([(0.1, 200)] * 97 + [(0.1, 500), (0.1, 0), (9.0, 429)])
    assert (summary["errors"], summary["rate_limited"], summary["p95_s"]) == (2, 1, 0.1)
    assert not lt.reads_pass(summary)                      # 2 of 99 is over 1%
    assert lt.reads_pass(lt.reads_summary([(0.1, 200)] * 100))
    assert not lt.reads_pass(lt.reads_summary([(0.6, 200)] * 100))
    assert not lt.reads_pass(lt.reads_summary([]))         # nothing measured is not a pass


@pytest.mark.parametrize("seconds, status, ok", [(15, "succeeded", True), (25, "succeeded", False),
                                                  (15, "fallback", True), (15, "error", False)])
def test_run_targets(seconds, status, ok):
    summary = lt.runs_summary([{"seconds": seconds, "status": status}] * 20)
    assert summary["pass"] is ok
    assert summary["fallback"] == (20 if status == "fallback" else 0)      # reported, not hidden


def test_cap_verdict():
    good, retry = [202] * 4 + [429] * 6, [None] * 4 + ["30"] * 6
    assert lt.cap_verdict(good, retry)
    assert not lt.cap_verdict([202] * 5 + [429] * 5, [None] * 5 + ["30"] * 5)
    assert not lt.cap_verdict(good, [None] * 10)           # a 429 without a retry hint fails
    assert not lt.cap_verdict([202] * 4 + [503] * 6, retry)


# ---------------- a small fake API ----------------
class FakeApi:
    def __init__(self, leaks: tuple[str, ...] = (), cap: int = 4):
        self.leaks, self.cap, self.active, self.runs = leaks, cap, {}, 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        user = request.headers["Authorization"]
        path, method = request.url.path, request.method
        if path == "/me":
            return httpx.Response(200, json={"user_id": user})
        if path == "/claims":
            return httpx.Response(200, json=[{"claim_id": "CLM-2024-2001"}])
        if path == "/review-queue":
            return httpx.Response(200, json=[])
        if path.startswith("/runs/"):
            if user == "bob" and "poll" not in self.leaks:
                return httpx.Response(403, json={"detail": "Claim access refused"})
            self.active.pop(path.split("/")[-1], None)
            return httpx.Response(200, json={"status": "succeeded", "error": None})
        claim = path.split("/")[2]
        if user == "bob" and claim in (smoke_deploy.ALICE_CLAIM, smoke_deploy.UNKNOWN_CLAIM) \
                and not (claim == smoke_deploy.ALICE_CLAIM and "read" in self.leaks):
            return httpx.Response(403, json={"detail": "Claim access refused"})
        if method == "POST" and path.endswith("/recommendation"):
            running = next((r for r, c in self.active.items() if c == claim), None)
            if running is None and len(self.active) >= self.cap:
                return httpx.Response(429, headers={"Retry-After": "30"}, json={})
            if running is None:
                self.runs += 1
                running = f"run{self.runs}"
                self.active[running] = claim
            return httpx.Response(202, json={"run_id": running, "status": "queued"})
        if path.endswith("/recommendation"):
            return httpx.Response(200, json={"claim_status": "Pending Review", "claim_version": 1, "decision": None,
                                             "recommendation": {"recommendation_id": "r", "payload": {
                                                 "outcome": "FLAG", "route_target": None, "generated_by": "model"}}})
        return httpx.Response(200, json={})


def run_two_user(api: FakeApi):
    with httpx.Client(base_url="http://x", transport=httpx.MockTransport(api)) as http:
        return smoke_deploy.two_user(http, lambda: {"Authorization": "alice"}, lambda: {"Authorization": "bob"},
                                     poll_seconds=0)


def test_two_user_check_passes_when_bob_is_refused_everything():
    results = run_two_user(FakeApi())
    assert len(results) == 15 and all(ok for _, ok, _ in results), [r for r in results if not r[1]]


@pytest.mark.parametrize("leak, check", [("read", "bob: read her claim"), ("poll", "bob: poll her run")])
def test_two_user_check_fails_on_a_leak(leak, check):
    assert [n for n, ok, _ in run_two_user(FakeApi(leaks=(leak,))) if not ok][0] == check


def claims(n: int) -> list[str]:
    return [f"CLM-2024-{3000 + i}" for i in range(n)]


def with_api(api, scenario):
    async def go():
        async with httpx.AsyncClient(base_url="http://x", transport=httpx.MockTransport(api)) as http:
            return await scenario(http, lambda: {"Authorization": "sam"})
    return asyncio.run(go())


def test_the_cap_phase_passes_at_four_and_fails_at_five():
    result = with_api(FakeApi(cap=4), lambda h, a: lt.phase_cap(h, a, claims(12), poll_seconds=0))
    assert result["pass"] and result["burst"] == {"202": 4, "429": 6, "other": 0}
    assert not with_api(FakeApi(cap=5), lambda h, a: lt.phase_cap(h, a, claims(12), poll_seconds=0))["pass"]


def test_latency_phase_does_the_requested_number_of_runs_even_with_fewer_claims():
    result = with_api(FakeApi(), lambda h, a: lt.phase_latency(h, a, claims(6), total=20, poll_seconds=0.001))
    assert result["summary"]["runs"] == 20 and result["summary"]["failed"] == 0
    assert result["summary"]["median_s"] is not None


def test_the_agreed_end_state_is_live_with_the_normal_limit():
    text = lt.settings("live")
    assert 'recommendation_mode     = "live"' in text and "waf_limit_per_5_minutes = 2000" in text
    assert "services_enabled        = true" in text and "mock_run_delay_seconds  = 0" in text


def test_the_report_holds_no_address():
    text = lt.markdown({"when": "now", "cap": {"pass": True}})
    assert "http" not in text and "cloudfront" not in json.dumps(text)


def test_server_timing_is_read_and_junk_is_skipped():
    assert lt.server_timing("obo;dur=12.5, total;dur=80") == {"obo": 12.5, "total": 80.0}
    assert lt.server_timing("") == {} and lt.server_timing("cache, db;dur=x") == {}
    rows = [{"obo": 10.0, "total": 20.0}, {"obo": 30.0}]
    assert lt.steps_summary(rows) == {"obo": {"p50_ms": 10, "p95_ms": 30}, "total": {"p50_ms": 20, "p95_ms": 20}}
    assert lt.steps_summary([]) == {}


def test_read_phase_judges_think_time_levels_only_and_reports_steps():
    def api(request):
        return httpx.Response(200, json=[], headers={"Server-Timing": "tool;dur=5, total;dur=7"})

    found = with_api(api, lambda h, a: lt.phase_reads(h, a, claims(3), levels=(1,), seconds=0.05,
                                                      think=(0.001, 0.002), max_levels=(2,), max_seconds=0.05))
    assert found["1_users"]["pass"] and "pass" not in found["max_2_users"]
    assert found["1_users"]["steps"]["tool"]["p50_ms"] == 5 and "outside_api" in found["max_2_users"]["steps"]
    assert "| max_2_users |" in lt.markdown({"when": "now", "reads": found})


def test_the_wrong_signed_in_user_stops_the_run():
    with httpx.Client(base_url="http://x", transport=httpx.MockTransport(FakeApi())) as http:
        lt.require_user(http, lambda: {"Authorization": "sam"}, "sam")
        with pytest.raises(SystemExit, match="signed in as 'alice', not 'sam'"):
            lt.require_user(http, lambda: {"Authorization": "alice"}, "sam")
    refused = httpx.MockTransport(lambda request: httpx.Response(401, json={}))
    with httpx.Client(base_url="http://x", transport=refused) as http, pytest.raises(SystemExit):
        lt.require_user(http, lambda: {"Authorization": "sam"}, "sam")


def test_a_level_cut_short_by_errors_says_so_and_cannot_pass():
    def api(request):
        return httpx.Response(403, json={}) if request.url.path == "/review-queue" else httpx.Response(200, json=[])

    found = with_api(api, lambda h, a: lt.phase_reads(h, a, claims(3), levels=(2,), seconds=30,
                                                      think=(0.001, 0.002), max_levels=(), max_seconds=0))["2_users"]
    assert found["stopped_early"] and not found["pass"] and set(found["error_statuses"]) == {"403"}
    assert found["per_second"] > 3                      # over the time actually run, not the 30 s planned
    assert "403" in lt.markdown({"when": "now", "reads": {"2_users": found}})


def test_the_mixed_level_runs_first_and_keeps_each_persons_first_read():
    seen = []

    def api(request):
        user, path = request.headers["Authorization"], request.url.path
        seen.append((user, path))
        obo = 150 if [u for u, _ in seen].count(user) == 1 else 0
        return httpx.Response(200, json=[], headers={"Server-Timing": f"obo;dur={obo}, total;dur={obo + 200}"})

    people = [(name, lambda name=name: {"Authorization": name}, [claim])
              for name, claim in (("sam", "CLM-1"), ("alice", "CLM-2"), ("bob", "CLM-3"))]
    found = with_api(api, lambda h, a: lt.phase_reads(h, a, claims(3), levels=(1,), seconds=0.1,
                                                      think=(0.001, 0.002), max_levels=(), people=people))
    assert list(found) == ["mixed_3_users", "1_users"]
    assert {n: r["obo_ms"] for n, r in found["mixed_3_users"]["first_reads"].items()} == \
        {"sam": 150, "alice": 150, "bob": 150}
    assert all("CLM-2" in p for u, p in seen if u == "alice" and "CLM" in p)      # only her own claims
    assert "first_reads" not in found["1_users"]
    assert "| bob | 200 | 150.0 |" in lt.markdown({"when": "now", "reads": found})


def test_a_wrong_account_is_asked_again_then_gives_up(monkeypatch):
    got = iter(["alice", "sam"])
    monkeypatch.setattr(lt, "require_user", lambda http, headers, user: None if headers == user else
                        (_ for _ in ()).throw(SystemExit("wrong")))
    assert lt.signed_in("http://x", "sam", lambda user: next(got)) == "sam"
    with pytest.raises(SystemExit):
        lt.signed_in("http://x", "sam", lambda user: "bob", attempts=2)
