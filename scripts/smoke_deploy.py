"""Checks on the deployed stack that need no sign-in.  python -m scripts.smoke_deploy https://<id>.cloudfront.net <alb-dns>"""
from __future__ import annotations

import sys

import httpx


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


def main() -> int:
    results = checks(sys.argv[1].rstrip("/"), sys.argv[2])
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name} ({detail})")
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
