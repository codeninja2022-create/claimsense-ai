"""Checks on the deployed stack.

    python -m scripts.smoke_deploy <url> <alb-dns>          # no sign-in (also run by CI)
    python -m scripts.smoke_deploy <url> <alb-dns> --two-user
        # also: alice and bob sign in by device code; bob must be refused alice's claim. Needs a person, so not in CI.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
AS_OF = "2024-12-31"
ALICE_CLAIM = "CLM-2024-1800"            # assigned to alice
UNKNOWN_CLAIM = "CLM-2024-9999"


def checks(url: str, alb_dns: str) -> list[tuple[str, bool, str]]:
    client = httpx.Client(timeout=15, follow_redirects=False)
    found = []

    def add(name, response, ok):
        found.append((name, ok, str(response.status_code)))

    health = client.get(f"{url}/healthz")
    add("API health", health, health.status_code == 200 and health.json() == {"status": "ok"})
    home = client.get(f"{url}/")
    add("web page served", home, home.status_code == 200 and 'id="root"' in home.text)
    for name, headers in (("no token refused", {}), ("dev header refused", {"X-Dev-User": "alice"}),
                          ("bad token refused", {"Authorization": "Bearer a.b.c"})):
        response = client.get(f"{url}/claims", headers=headers)
        add(name, response, response.status_code == 401)
    plain = client.get(url.replace("https://", "http://") + "/")
    add("http redirects to https", plain, plain.status_code == 301)
    try:
        direct = httpx.get(f"http://{alb_dns}/healthz", timeout=8)
        found.append(("load balancer not public", False, str(direct.status_code)))
    except httpx.TransportError as exc:
        found.append(("load balancer not public", True, type(exc).__name__))
    return found


class SignIn:
    """One user's device-code sign-in. Tokens stay in memory, are refreshed silently and are never printed."""

    def __init__(self, user: str):
        import msal

        self.user = user
        self.scope = os.getenv("ENTRA_API_SCOPE") or f"api://{os.environ['ENTRA_API_CLIENT_ID']}/claims"
        self.app = msal.PublicClientApplication(
            os.environ["ENTRA_WEB_CLIENT_ID"],
            authority=f"https://login.microsoftonline.com/{os.environ['ENTRA_TENANT_ID']}")
        flow = self.app.initiate_device_flow(scopes=[self.scope])
        if "user_code" not in flow:
            raise SystemExit(f"device flow failed: {flow.get('error')}")
        print(f"\nSIGN IN AS {user.upper()} (private window): {flow['message']}", flush=True)
        result = self.app.acquire_token_by_device_flow(flow)
        if "access_token" not in result:
            raise SystemExit(f"sign-in failed for {user}: {result.get('error')}")

    def __call__(self) -> dict[str, str]:
        result = self.app.acquire_token_silent([self.scope], account=self.app.get_accounts()[0])
        if not result or "access_token" not in result:
            raise SystemExit(f"{self.user}'s sign-in expired")
        return {"Authorization": f"Bearer {result['access_token']}"}


def two_user(http, alice, bob, claim: str = ALICE_CLAIM, poll_seconds: float = 1) -> list[tuple[str, bool, str]]:
    """`alice` and `bob` return request headers. Bob is refused everything about alice's claim, with the same body as
    for a claim that does not exist, and can still read his own (so the refusals are not a broken token)."""
    found: list[tuple[str, bool, str]] = []

    def add(name, ok, detail):
        found.append((name, ok, str(detail)))

    for who, headers in (("alice", alice), ("bob", bob)):
        me = http.get("/me", headers=headers())
        add(f"signed in as {who}", me.status_code == 200 and me.json()["user_id"] == who, me.status_code)
    if not all(ok for _, ok, _ in found):
        return found

    mine = http.get(f"/claims/{claim}", headers=alice())
    add("alice reads her claim", mine.status_code == 200, mine.status_code)
    unknown = http.get(f"/claims/{UNKNOWN_CLAIM}", headers=bob())

    def refused(name, response):
        add(name, response.status_code == 403 and response.content == unknown.content, response.status_code)

    add("unknown claim is 403", unknown.status_code == 403, unknown.status_code)
    refused("bob: read her claim", http.get(f"/claims/{claim}", headers=bob()))
    refused("bob: read her draft", http.get(f"/claims/{claim}/recommendation", headers=bob()))
    refused("bob: read her history", http.get(f"/claims/{claim}/history", headers=bob()))
    refused("bob: start a run on it", http.post(f"/claims/{claim}/recommendation?as_of={AS_OF}", headers=bob()))

    started = http.post(f"/claims/{claim}/recommendation?as_of={AS_OF}", headers=alice())
    add("alice starts a run", started.status_code == 202, started.status_code)
    if started.status_code != 202:
        return found
    run_id = started.json()["run_id"]
    refused("bob: poll her run", http.get(f"/runs/{run_id}", headers=bob()))
    for _ in range(180):
        run = http.get(f"/runs/{run_id}", headers=alice()).json()
        if run["status"] not in ("queued", "running"):
            break
        time.sleep(poll_seconds)
    current = http.get(f"/claims/{claim}/recommendation", headers=alice()).json()
    draft = current.get("recommendation")
    add("alice has a draft", draft is not None, run["status"])
    if draft is None:
        return found
    payload = draft["payload"]
    body = {"recommendation_id": draft["recommendation_id"], "action": "confirm", "final_outcome": payload["outcome"],
            "route_target": payload["route_target"], "expected_claim_version": current["claim_version"]}
    refused("bob: decide on her draft", http.post(f"/claims/{claim}/decision", json=body, headers={
        **bob(), "Idempotency-Key": f"smoke-{uuid.uuid4()}"}))
    after = http.get(f"/claims/{claim}/recommendation", headers=alice()).json()
    add("nothing was decided", after["claim_status"] == current["claim_status"]
        and after["decision"] == current["decision"], after["claim_status"])

    own = http.get("/claims", headers=bob()).json()
    add("her claim is not in bob's list", claim not in [c["claim_id"] for c in own], len(own))
    first = http.get(f"/claims/{own[0]['claim_id']}", headers=bob()) if own else None
    add("bob reads his own claim", first is not None and first.status_code == 200,
        first.status_code if first is not None else "no claims")
    return found


def report(results) -> bool:
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name} ({detail})")
    return all(ok for _, ok, _ in results)


def main() -> int:
    url, alb_dns = sys.argv[1].rstrip("/"), sys.argv[2]
    results = checks(url, alb_dns)
    if "--two-user" in sys.argv[3:]:
        from env_config import load_env

        load_env()
        alice, bob = SignIn("alice"), SignIn("bob")
        with httpx.Client(base_url=url, timeout=30) as http:
            results += two_user(http, alice, bob)
        out = ROOT / "evidence" / "module12" / "two_user_aws.json"      # names and status codes only
        out.write_text(json.dumps([{"check": n, "pass": ok, "detail": d} for n, ok, d in results], indent=1) + "\n",
                       encoding="utf-8")
    return 0 if report(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
