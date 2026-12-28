"""Microsoft Entra ID configuration and access-token verification (token version 2).

Shared by the API (audience = API app) and the MCP server (audience = MCP app). Tokens are verified, never just
decoded: signature (tenant JWKS, RS256 only), issuer, tenant, audience, expiry. Tokens live in memory only and are
never logged."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable

import jwt

LEEWAY_SECONDS = 60
DEFAULT_ROLES = {"adjuster": "adjuster", "senior_adjuster": "senior_adjuster", "siu": "siu", "auditor": "auditor"}


class TokenError(Exception):
    """The token is not acceptable. `reason` is safe to audit (it never contains the token)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class EntraConfig:
    tenant_id: str
    api_client_id: str
    mcp_client_id: str
    api_client_secret: str = field(default="", repr=False)
    api_scope_name: str = "claims"      # scope names come from config; comparisons ignore case
    mcp_scope_name: str = "read"
    mcp_write_scope_name: str = "Decide"    # the scope that lets a token write (record decisions, drafts, requests)
    web_client_id: str = ""             # the only app allowed to call the API (the token's azp); empty = nobody
    role_map: dict = field(default_factory=lambda: dict(DEFAULT_ROLES))   # app role value -> our role

    @property
    def issuer(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/v2.0"

    @property
    def jwks_url(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/discovery/v2.0/keys"

    @property
    def authority(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}"

    @property
    def mcp_scope(self) -> str:
        """The full scope string the API asks for in the on-behalf-of exchange."""
        return os.getenv("ENTRA_MCP_SCOPE") or f"api://{self.mcp_client_id}/{self.mcp_scope_name}"

    @property
    def mcp_write_scope(self) -> str:
        return os.getenv("ENTRA_MCP_WRITE_SCOPE_FULL") or f"api://{self.mcp_client_id}/{self.mcp_write_scope_name}"

    @classmethod
    def from_env(cls) -> "EntraConfig | None":
        """None when Entra is not configured (local mode only)."""
        need = ("ENTRA_TENANT_ID", "ENTRA_API_CLIENT_ID", "ENTRA_MCP_CLIENT_ID")
        if not all(os.getenv(name) for name in need):
            return None

        def scope_name(env_full: str, env_name: str, default: str) -> str:
            return os.getenv(env_name) or (os.getenv(env_full, "").rsplit("/", 1)[-1] or default)

        role_map = dict(DEFAULT_ROLES)
        for pair in filter(None, os.getenv("ENTRA_ROLE_MAP", "").split(",")):   # "AppRoleValue=our_role,..."
            key, _, value = pair.partition("=")
            role_map[key.strip().lower().replace("-", "_")] = value.strip()
        return cls(
            tenant_id=os.environ["ENTRA_TENANT_ID"], api_client_id=os.environ["ENTRA_API_CLIENT_ID"],
            mcp_client_id=os.environ["ENTRA_MCP_CLIENT_ID"], web_client_id=os.getenv("ENTRA_WEB_CLIENT_ID", ""),
            api_client_secret=os.getenv("ENTRA_API_CLIENT_SECRET", ""),
            api_scope_name=scope_name("ENTRA_API_SCOPE", "ENTRA_API_SCOPE_NAME", "claims"),
            mcp_scope_name=scope_name("ENTRA_MCP_SCOPE", "ENTRA_MCP_SCOPE_NAME", "read"),
            mcp_write_scope_name=os.getenv("ENTRA_MCP_WRITE_SCOPE", "Decide"),
            role_map=role_map)


@dataclass(frozen=True)
class Claims:
    oid: str
    roles: tuple[str, ...]          # already mapped to our role names; unknown app roles are dropped
    scopes: frozenset[str]          # lower-cased
    azp: str | None
    audience: str


KeyResolver = Callable[[str], object]


def jwks_key_resolver(config: EntraConfig) -> KeyResolver:
    """Signing key by `kid` from the tenant JWKS (cached; refetched once on an unknown kid)."""
    client = jwt.PyJWKClient(config.jwks_url, cache_keys=True, lifespan=3600)
    return lambda token: client.get_signing_key_from_jwt(token).key


class EntraVerifier:
    def __init__(self, config: EntraConfig, audience: str, key_resolver: KeyResolver | None = None):
        self.config = config
        self.audience = audience
        self.key_resolver = key_resolver or jwks_key_resolver(config)

    def verify(self, token: str, *, required_scope: str | None = None, required_azp: str | None = None) -> Claims:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256":
                raise TokenError("alg not RS256")
            key = self.key_resolver(token)
            claims = jwt.decode(
                token, key, algorithms=["RS256"], audience=self.audience, issuer=self.config.issuer,
                leeway=LEEWAY_SECONDS, options={"require": ["exp", "iss", "aud"]})
        except TokenError:
            raise
        except jwt.ExpiredSignatureError:
            raise TokenError("token expired") from None
        except jwt.InvalidAudienceError:
            raise TokenError("wrong audience") from None
        except jwt.InvalidIssuerError:
            raise TokenError("wrong issuer") from None
        except jwt.InvalidSignatureError:
            raise TokenError("bad signature") from None
        except (jwt.PyJWTError, ValueError) as exc:        # malformed, unknown kid, missing claim, ...
            raise TokenError(f"invalid token: {type(exc).__name__}") from None
        if claims.get("tid") != self.config.tenant_id:
            raise TokenError("wrong tenant")
        if claims.get("ver") != "2.0":
            raise TokenError("not a v2 token")
        oid = claims.get("oid")
        if not isinstance(oid, str) or not oid:
            raise TokenError("no oid")
        scopes = frozenset(str(claims.get("scp", "")).lower().split())
        if required_scope and required_scope.lower() not in scopes:
            raise TokenError("missing scope")
        azp = claims.get("azp")
        if required_azp and azp != required_azp:
            raise TokenError("wrong acting application")
        raw_roles = claims.get("roles") or []
        # app role values are compared lower-case with "-" read as "_": the API app's role for sam is
        # "senior-adjuster" and the MCP app's is "senior_adjuster" in this tenant
        norm = lambda r: r.lower().replace("-", "_")  # noqa: E731
        roles = tuple(sorted({self.config.role_map[norm(r)] for r in raw_roles
                              if isinstance(r, str) and norm(r) in self.config.role_map}))
        return Claims(oid=oid.lower(), roles=roles, scopes=scopes, azp=azp, audience=self.audience)
