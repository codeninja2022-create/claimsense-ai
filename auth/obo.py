"""On-behalf-of exchange (Entra): the API trades the user's API token for a token meant only for MCP.

grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer, requested_token_use=on_behalf_of, done by MSAL.
The result is a delegated token: `oid` is the user, `azp` is this API. Tokens stay in memory; MSAL's cache is
in-process only and keyed by user. Nothing here logs or stores a token."""
from __future__ import annotations

from auth.entra import EntraConfig


class OboError(Exception):
    """The exchange failed. `reason` carries Entra's error code, never a token."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class OboExchanger:
    def __init__(self, config: EntraConfig):
        import msal

        self.config = config
        self._app = msal.ConfidentialClientApplication(
            config.api_client_id, client_credential=config.api_client_secret, authority=config.authority)

    def __call__(self, user_token: str) -> str:
        result = self._app.acquire_token_on_behalf_of(user_assertion=user_token, scopes=[self.config.mcp_scope])
        if "access_token" not in result:
            raise OboError(str(result.get("error", "obo_failed")))
        return result["access_token"]
