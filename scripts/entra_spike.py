"""Spike: sign in as a test user with Microsoft Entra ID, then make one on-behalf-of (OBO) exchange to the MCP app.

    pip install msal python-dotenv
    python scripts/entra_spike.py [--login-hint alice@yourtenant.onmicrosoft.com]

Reads these names from your local .env (values are never printed):
    ENTRA_TENANT_ID  ENTRA_WEB_CLIENT_ID  ENTRA_API_CLIENT_ID  ENTRA_API_CLIENT_SECRET  ENTRA_MCP_CLIENT_ID
Optional: ENTRA_API_SCOPE (default api://<api client id>/claims), ENTRA_MCP_SCOPE (default api://<mcp client id>/read).

Steps:
  1. Device-code sign-in through the claimsense-web public client for the API scope. You open the printed
     URL, enter the code and sign in as a test user (alice, bob, sam, siu_sue or audrey).
  2. OBO: the claimsense-api confidential client sends that user token as the assertion
     (grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer, requested_token_use=on_behalf_of) and asks for the MCP scope.
  3. Prints ONLY the decoded claims of both access tokens (unverified: this is a spike) and a short checklist of
     what the MCP verifier will need to see. No token, secret or password is printed or saved.

Not yet run against your tenant. Errors are printed exactly, with a hint for the common AADSTS codes.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path

try:
    import msal
except ImportError:  # pragma: no cover
    sys.exit("missing dependency: pip install msal python-dotenv")

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("ENTRA_TENANT_ID", "ENTRA_WEB_CLIENT_ID", "ENTRA_API_CLIENT_ID",
            "ENTRA_API_CLIENT_SECRET", "ENTRA_MCP_CLIENT_ID")

HINTS = {
    "AADSTS65001": "Consent is missing. Sign-in: the user or an admin must consent to the claimsense-web -> API 'claims' "
                   "permission. OBO: grant admin consent for the API -> MCP 'read' permission.",
    "AADSTS7000218": "claimsense-web is not allowed to use a public-client flow. App registration -> Authentication -> "
                     "Advanced settings -> 'Allow public client flows' = Yes.",
    "AADSTS50105": "This user is not assigned to the app (user assignment required). Assign the user to claimsense-api "
                   "(and claimsense-mcp) in Enterprise applications -> Users and groups.",
    "AADSTS500011": "The resource (API or MCP) was not found: check the Application ID URI / scope name and that the "
                    "service principal exists in this tenant.",
    "AADSTS70011": "The scope is invalid. Check ENTRA_API_SCOPE / ENTRA_MCP_SCOPE against 'Expose an API'.",
    "AADSTS7000215": "The API client secret is wrong or is the secret ID, not the secret value.",
    "AADSTS700016": "The client id was not found in this tenant: check the ENTRA_*_CLIENT_ID values.",
    "AADSTS50013": "The assertion is not valid for this API (audience or issuer mismatch). Check token version 2 "
                   "(accessTokenAcceptedVersion) on the API app.",
    "AADSTS240002": "The input token is not an access token for this API (an ID token was sent).",
    "AADSTS50076": "Multi-factor authentication or conditional access is required for this exchange.",
    "AADSTS50079": "Multi-factor authentication enrolment is required for this user.",
}


def decode_claims(jwt_token: str) -> dict:
    body = jwt_token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def hint_for(result: dict) -> str:
    text = f"{result.get('error', '')} {result.get('error_description', '')}"
    for code, hint in HINTS.items():
        if code in text:
            return f"{code}: {hint}"
    return "No specific hint; the error above is exact."


def report_error(doing: str, result: dict) -> int:
    print(f"[spike] FAILED while {doing}.")
    print(f"[spike] error: {result.get('error')}")
    print(f"[spike] error_description: {result.get('error_description')}")
    print(f"[spike] hint: {hint_for(result)}")
    return 1


def checklist(user: dict, obo: dict, env: dict) -> list[tuple[str, bool, str]]:
    tenant = env["ENTRA_TENANT_ID"]
    rows = [
        ("user token: iss is the v2 issuer of this tenant", user.get("iss") == f"https://login.microsoftonline.com/{tenant}/v2.0", f"iss={user.get('iss')}"),
        ("user token: aud is the API client id", user.get("aud") == env["ENTRA_API_CLIENT_ID"], f"aud={user.get('aud')}"),
        ("user token: scp contains claims", "claims" in str(user.get("scp", "")).lower().split(), f"scp={user.get('scp')}"),
        ("user token: has roles", bool(user.get("roles")), f"roles={user.get('roles')}"),
        ("user token: has oid", bool(user.get("oid")), f"oid={user.get('oid')}"),
        ("OBO token: iss is the v2 issuer of this tenant", obo.get("iss") == f"https://login.microsoftonline.com/{tenant}/v2.0", f"iss={obo.get('iss')}"),
        ("OBO token: aud is the MCP client id", obo.get("aud") == env["ENTRA_MCP_CLIENT_ID"], f"aud={obo.get('aud')}"),
        ("OBO token: azp is the API client id (who acted)", obo.get("azp") == env["ENTRA_API_CLIENT_ID"], f"azp={obo.get('azp')}"),
        ("OBO token: scp contains read", "read" in str(obo.get("scp", "")).lower().split(), f"scp={obo.get('scp')}"),
        ("OBO token: has roles", bool(obo.get("roles")), f"roles={obo.get('roles')}"),
        ("OBO token: same user (oid) as the user token", obo.get("oid") == user.get("oid") and bool(obo.get("oid")), ""),
    ]
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--login-hint", help="user principal name to prefill at sign-in")
    args = ap.parse_args()

    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    missing = [name for name in REQUIRED if not os.getenv(name)]
    if missing:
        print(f"[spike] missing in the environment / .env: {', '.join(missing)}")
        return 2
    env = {name: os.environ[name] for name in REQUIRED}
    api_scope = os.getenv("ENTRA_API_SCOPE") or f"api://{env['ENTRA_API_CLIENT_ID']}/claims"
    mcp_scope = os.getenv("ENTRA_MCP_SCOPE") or f"api://{env['ENTRA_MCP_CLIENT_ID']}/read"
    authority = f"https://login.microsoftonline.com/{env['ENTRA_TENANT_ID']}"
    print(f"[spike] sign-in scope: {api_scope}\n[spike] OBO scope:     {mcp_scope}")

    # 1. device-code sign-in as the test user
    web = msal.PublicClientApplication(env["ENTRA_WEB_CLIENT_ID"], authority=authority)
    flow = web.initiate_device_flow(scopes=[api_scope])
    if "user_code" not in flow:
        return report_error("starting the device-code flow", flow)
    print(f"[spike] {flow['message']}", flush=True)
    result = web.acquire_token_by_device_flow(flow)
    if "access_token" not in result:
        return report_error("device-code sign-in", result)
    user_token = result["access_token"]
    user_claims = decode_claims(user_token)

    # 2. one on-behalf-of exchange, as the API
    api = msal.ConfidentialClientApplication(
        env["ENTRA_API_CLIENT_ID"], client_credential=env["ENTRA_API_CLIENT_SECRET"], authority=authority)
    obo_result = api.acquire_token_on_behalf_of(user_assertion=user_token, scopes=[mcp_scope])
    if "access_token" not in obo_result:
        print("[spike] user token claims (sign-in worked):")
        print(json.dumps(user_claims, indent=2, sort_keys=True))
        return report_error("the on-behalf-of exchange to MCP", obo_result)
    obo_claims = decode_claims(obo_result["access_token"])

    # 3. claims only
    print("\n[spike] USER token claims (audience: API), decoded, unverified:")
    print(json.dumps(user_claims, indent=2, sort_keys=True))
    print("\n[spike] OBO token claims (audience: MCP), decoded, unverified:")
    print(json.dumps(obo_claims, indent=2, sort_keys=True))
    print("\n[spike] checklist (what the API and MCP verifiers will rely on):")
    rows = checklist(user_claims, obo_claims, env)
    for label, ok, detail in rows:
        print(f"  [{'PASS' if ok else 'FAIL'}] {label} {detail if not ok else ''}".rstrip())
    print(f"[spike] expires_in: user={result.get('expires_in')}s obo={obo_result.get('expires_in')}s; "
          f"refresh token on OBO result: {'refresh_token' in obo_result}")
    print("[spike] RESULT: " + ("OBO works and the claims we need are present." if all(ok for _, ok, _ in rows)
                                else "OBO returned a token, but some claims differ from the plan. See the FAIL lines."))
    return 0 if all(ok for _, ok, _ in rows) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("[spike] interrupted")
        sys.exit(130)
