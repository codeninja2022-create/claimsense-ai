"""Entra-shaped tokens signed with a local RSA key, plus a matching key resolver. No tenant, no network."""
from __future__ import annotations

import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from auth.entra import EntraConfig

CONFIG = EntraConfig(
    tenant_id="11111111-1111-1111-1111-111111111111",
    api_client_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    mcp_client_id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    api_client_secret="not-a-real-secret",
    mcp_scope_name="Read",      # the real tenant names it with a capital R
    web_client_id="cccccccc-cccc-cccc-cccc-cccccccccccc",
)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

OIDS = {  # fake object ids for the test users
    "alice": "00000000-0000-0000-0000-00000000a11c",
    "bob": "00000000-0000-0000-0000-0000000000b0",
    "sam": "00000000-0000-0000-0000-000000005a11",
    "siu_sue": "00000000-0000-0000-0000-0000000051c0",
    "audrey": "00000000-0000-0000-0000-00000000a0d1",
}
ROLE = {"alice": "adjuster", "bob": "adjuster", "sam": "senior_adjuster", "siu_sue": "siu", "audrey": "auditor"}


def resolver(token: str):
    return KEY.public_key()


def make_token(*, aud: str, user: str = "alice", scp: str = "claims", azp: str | None = None,
               roles: list[str] | None = None, key=KEY, alg: str = "RS256", expires_in: int = 3600, **overrides) -> str:
    now = int(time.time())
    claims = {"iss": CONFIG.issuer, "aud": aud, "tid": CONFIG.tenant_id, "ver": "2.0", "oid": OIDS[user],
              "sub": f"sub-{user}", "scp": scp, "roles": [ROLE[user]] if roles is None else roles,
              "iat": now, "nbf": now, "exp": now + expires_in}
    if azp:
        claims["azp"] = azp
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": "test-key"})


def user_token(user: str = "alice", **kw) -> str:
    """What the API receives: audience = API app, scope claims, acquired by the web app."""
    return make_token(aud=CONFIG.api_client_id, user=user, scp="claims", azp=CONFIG.web_client_id, **kw)


def obo_token(user: str = "alice", scp: str = "Read", **kw) -> str:
    """What MCP receives: audience = MCP app, scope Read (or Decide), acting application = the API."""
    return make_token(aud=CONFIG.mcp_client_id, user=user, scp=scp, azp=CONFIG.api_client_id, **kw)
