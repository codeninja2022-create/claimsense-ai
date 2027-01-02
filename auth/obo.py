"""On-behalf-of exchange (Entra): the API trades the user's API token for a token meant only for MCP.

grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer, requested_token_use=on_behalf_of, done by MSAL.
The result is a delegated token: `oid` is the user, `azp` is this API.

MSAL asks Entra again on every on-behalf-of call (about 150 ms), so READ tokens are cached here until shortly before
they expire. The key is a hash of the caller's own API token, so a token is only ever returned to a request that
presented that exact token; the API verifies it (signature, expiry) before it gets here. Write (Decide) tokens are
never cached. Tokens stay in memory; nothing here logs or stores one."""
from __future__ import annotations

import hashlib
import re
import threading
import time

from auth.entra import EntraConfig


class OboError(Exception):
    """The exchange failed. `reason` carries Entra's error code, never a token."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


EXPIRY_MARGIN_S = 60          # stop using a cached token this long before Entra says it expires
MAX_CACHED = 500              # bounded memory; one entry per signed-in session


class OboExchanger:
    def __init__(self, config: EntraConfig, app=None, clock=time.monotonic):
        self.config = config
        if app is None:
            import msal

            app = msal.ConfidentialClientApplication(
                config.api_client_id, client_credential=config.api_client_secret, authority=config.authority)
        self._app = app
        self._clock = clock
        self._cache: dict[bytes, tuple[str, float]] = {}      # hash of the user token -> (MCP token, use until)
        self._lock = threading.Lock()

    def __call__(self, user_token: str, scope: str = "read") -> str:
        """scope "read": the pipeline token (Read only). scope "decide": the write token (Decide), held by API
        route handlers only and never handed to the agent pipeline."""
        key = hashlib.sha256(user_token.encode()).digest() if scope == "read" else None
        if key is not None:
            with self._lock:
                hit = self._cache.get(key)
            if hit and hit[1] > self._clock():
                return hit[0]
        asked = self._clock()
        full = self.config.mcp_write_scope if scope == "decide" else self.config.mcp_scope
        result = self._app.acquire_token_on_behalf_of(user_assertion=user_token, scopes=[full])
        if "access_token" not in result:
            # Entra's error code plus its AADSTS number (e.g. invalid_grant AADSTS65001 = consent missing). Never a token.
            code = re.search(r"AADSTS\d+", str(result.get("error_description", "")))
            raise OboError(" ".join(filter(None, (str(result.get("error", "obo_failed")), code.group(0) if code else None))))
        lifetime = float(result.get("expires_in") or 0) - EXPIRY_MARGIN_S      # unknown lifetime: do not cache
        if key is not None and lifetime > 0:
            self._remember(key, result["access_token"], asked + lifetime)
        return result["access_token"]

    def _remember(self, key: bytes, token: str, until: float) -> None:
        with self._lock:
            if key not in self._cache and len(self._cache) >= MAX_CACHED:
                now = self._clock()
                for old in [k for k, (_, expires) in self._cache.items() if expires <= now]:
                    del self._cache[old]
                while len(self._cache) >= MAX_CACHED:
                    del self._cache[next(iter(self._cache))]          # the oldest
            self._cache[key] = (token, until)
