"""Throwaway spike: can this AWS account do Cognito OAuth 2.0 token exchange (RFC 8693)?

    pip install boto3 requests
    python scripts/cognito_spike.py [--region us-east-1] [--profile NAME] [--scope claimsense-mcp/read]

Uses your local AWS credentials (the usual boto3 chain: env vars, ~/.aws, SSO profile). It:
  1. sts get-caller-identity (who and where you are)
  2. creates a throwaway Essentials user pool, a Managed Login domain, two resource servers
     (claimsense-api, claimsense-mcp), two app clients and one user
  3. signs the user in, gets the API client's actor token, makes ONE token exchange
     (audience claimsense-mcp, with actor token so the result carries `act`)
  4. prints ONLY the decoded payload of the exchanged token (not decoded-and-verified: this is a spike),
     or the exact error, and classifies it as PERMISSIONS vs TOKEN EXCHANGE NOT ENABLED vs other
  5. deletes the domain and the pool in `finally`, even on error or Ctrl-C

It never prints a token, secret or password. Cost: an Essentials pool with one user is inside the free tier;
the two client-credentials/exchange requests cost cents at most. Nothing here is used by the application.

Not yet run against a real account: parameter names for the token-exchange flows come from AWS's docs page and
may need adjusting. Any such error is printed as-is.
"""
from __future__ import annotations

import argparse
import base64
import json
import secrets
import string
import sys
import time

try:
    import boto3
    import requests
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
except ImportError as exc:  # pragma: no cover
    sys.exit(f"missing dependency ({exc.name}): pip install boto3 requests")

PERMISSION_CODES = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "UnauthorizedException"}
EXCHANGE_URN = "urn:ietf:params:oauth:grant-type:token-exchange"
ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"


def classify(text: str, code: str = "") -> str:
    """PERMISSIONS | EXCHANGE_NOT_ENABLED | OTHER, from an AWS error code and/or message."""
    blob = f"{code} {text}"
    if "OperationNotEnabledException" in blob:
        return "EXCHANGE_NOT_ENABLED"
    if code in PERMISSION_CODES or "AccessDenied" in blob or "not authorized to perform" in blob:
        return "PERMISSIONS"
    return "OTHER"


def explain(kind: str) -> str:
    return {
        "PERMISSIONS": "RESULT: PERMISSIONS. Your AWS identity is not allowed to do this. Ask for cognito-idp "
                       "(pool, domain, resource server, client, user) rights on this account; this says nothing "
                       "yet about token exchange.",
        "EXCHANGE_NOT_ENABLED": "RESULT: TOKEN EXCHANGE NOT ENABLED on this account (OperationNotEnabledException). "
                                "Open an AWS Support case to enable it; use the fallback in PLAN_M7.md meanwhile.",
        "OTHER": "RESULT: OTHER ERROR. See the exact message above; this is not a clear yes or no on token exchange.",
    }[kind]


def decode_payload(jwt_token: str) -> dict:
    body = jwt_token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def new_password() -> str:
    pool = string.ascii_letters + string.digits
    return "Aa1!" + "".join(secrets.choice(pool) for _ in range(20))


def step(msg: str) -> None:
    print(f"[spike] {msg}", flush=True)


def fail(exc: Exception, doing: str) -> int:
    code, message = "", str(exc)
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        message = exc.response.get("Error", {}).get("Message", message)
    print(f"[spike] FAILED while {doing}: {code or type(exc).__name__}: {message}")
    print(f"[spike] {explain(classify(message, code))}")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--region")
    ap.add_argument("--profile")
    ap.add_argument("--scope", default="", help="optional scope to request in the exchange (default: none)")
    args = ap.parse_args()

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    region = session.region_name
    if not region:
        print("[spike] no region: pass --region (for example us-east-1) or set AWS_DEFAULT_REGION")
        return 2

    # 1. who am I
    try:
        ident = session.client("sts").get_caller_identity()
    except NoCredentialsError:
        print("[spike] no AWS credentials found (env vars, ~/.aws/credentials or an SSO profile)")
        return 2
    except (ClientError, BotoCoreError) as exc:
        return fail(exc, "sts get-caller-identity")
    step(f"account={ident['Account']} arn={ident['Arn']} region={region}")

    idp = session.client("cognito-idp")
    tag = secrets.token_hex(4)
    pool_id = domain = None
    exit_code = 1
    try:
        # 2. pool, domain, resource servers, clients, user
        try:
            pool_id = idp.create_user_pool(
                PoolName=f"cs-spike-{tag}",
                UserPoolTier="ESSENTIALS",
                AdminCreateUserConfig={"AllowAdminCreateUserOnly": True},
                Policies={"PasswordPolicy": {"MinimumLength": 12}},
            )["UserPool"]["Id"]
        except (ClientError, BotoCoreError, ParamValidationLike) as exc:
            return fail(exc, "creating the Essentials user pool (if 'UserPoolTier' is unknown: pip install -U boto3)")
        step(f"created Essentials pool {pool_id}")

        domain = f"cs-spike-{tag}"
        try:
            idp.create_user_pool_domain(Domain=domain, UserPoolId=pool_id, ManagedLoginVersion=2)
            for ident_name in ("claimsense-api", "claimsense-mcp"):
                idp.create_resource_server(
                    UserPoolId=pool_id, Identifier=ident_name, Name=ident_name,
                    Scopes=[{"ScopeName": "read", "ScopeDescription": "spike scope"}])
            user_client = idp.create_user_pool_client(
                UserPoolId=pool_id, ClientName="spike-user", GenerateSecret=False,
                ExplicitAuthFlows=["ALLOW_ADMIN_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"],
            )["UserPoolClient"]["ClientId"]
            api_client = idp.create_user_pool_client(
                UserPoolId=pool_id, ClientName="spike-api", GenerateSecret=True,
                ExplicitAuthFlows=["ALLOW_REFRESH_TOKEN_AUTH",
                                   "ALLOW_TOKEN_EXCHANGE_DELEGATION", "ALLOW_TOKEN_EXCHANGE_IMPERSONATION"],
                AllowedOAuthFlows=["client_credentials"], AllowedOAuthFlowsUserPoolClient=True,
                AllowedOAuthScopes=["claimsense-mcp/read"],
            )["UserPoolClient"]
            api_client_id, api_secret = api_client["ClientId"], api_client["ClientSecret"]
            password = new_password()
            idp.admin_create_user(UserPoolId=pool_id, Username="spike_user", MessageAction="SUPPRESS",
                                  TemporaryPassword=password)
            idp.admin_set_user_password(UserPoolId=pool_id, Username="spike_user", Password=password, Permanent=True)
        except (ClientError, BotoCoreError) as exc:
            return fail(exc, "creating the domain, resource servers, clients or user")
        step("created Managed Login domain, 2 resource servers, 2 app clients, 1 user")

        # 3. user access token (the subject token)
        try:
            auth = idp.admin_initiate_auth(
                UserPoolId=pool_id, ClientId=user_client, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
                AuthParameters={"USERNAME": "spike_user", "PASSWORD": password})
            subject_token = auth["AuthenticationResult"]["AccessToken"]
        except (ClientError, BotoCoreError) as exc:
            return fail(exc, "signing the user in")
        step("user signed in; subject token obtained (not printed)")

        endpoint = f"https://{domain}.auth.{region}.amazoncognito.com/oauth2/token"
        basic = (api_client_id, api_secret)

        # 4. actor token = the API client's own client_credentials token (retry: a new domain takes a moment)
        actor_token = None
        for attempt in range(1, 7):
            resp = requests.post(endpoint, auth=basic, timeout=20, data={
                "grant_type": "client_credentials", "scope": "claimsense-mcp/read"})
            if resp.status_code == 200:
                actor_token = resp.json()["access_token"]
                break
            step(f"actor token attempt {attempt}: HTTP {resp.status_code} {resp.text[:300]}")
            time.sleep(10)
        if actor_token is None:
            print("[spike] FAILED while getting the actor token (client_credentials).")
            print(f"[spike] {explain(classify(resp.text))}")
            return 1
        step("actor token obtained (not printed)")

        # 5. the one exchange
        data = {
            "grant_type": EXCHANGE_URN,
            "subject_token": subject_token, "subject_token_type": ACCESS_TOKEN_TYPE,
            "actor_token": actor_token, "actor_token_type": ACCESS_TOKEN_TYPE,
            "audience": "claimsense-mcp",
        }
        if args.scope:
            data["scope"] = args.scope
        resp = requests.post(endpoint, auth=basic, timeout=20, data=data)
        if resp.status_code != 200:
            print(f"[spike] token exchange FAILED: HTTP {resp.status_code} {resp.text}")
            print(f"[spike] {explain(classify(resp.text))}")
            return 1
        body = resp.json()
        payload = decode_payload(body["access_token"])
        print("[spike] token exchange SUCCEEDED. Decoded payload of the exchanged token (unverified, no secrets):")
        print(json.dumps(payload, indent=2, sort_keys=True))
        print(f"[spike] issued_token_type={body.get('issued_token_type')} expires_in={body.get('expires_in')} "
              f"refresh_token_present={'refresh_token' in body}")
        print("[spike] has act claim:", "act" in payload, "| aud:", payload.get("aud"))
        exit_code = 0
        return exit_code
    except KeyboardInterrupt:
        print("[spike] interrupted")
        return 130
    finally:
        if pool_id:
            problems = []
            if domain:
                try:
                    idp.delete_user_pool_domain(Domain=domain, UserPoolId=pool_id)
                except (ClientError, BotoCoreError) as exc:
                    problems.append(f"domain {domain}: {exc}")
            try:
                idp.delete_user_pool(UserPoolId=pool_id)
            except (ClientError, BotoCoreError) as exc:
                problems.append(f"pool {pool_id}: {exc}")
            if problems:
                print("[spike] CLEANUP FAILED, delete these by hand:", "; ".join(problems))
            else:
                step(f"deleted pool {pool_id} and its domain")


class ParamValidationLike(Exception):
    """Placeholder so the except clause above also names botocore's ParamValidationError by base type."""


if __name__ == "__main__":
    sys.exit(main())
