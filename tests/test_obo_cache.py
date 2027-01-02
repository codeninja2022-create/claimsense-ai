"""The on-behalf-of cache (auth/obo.py): read tokens only, per user token, until expiry, never logged."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from api.claimsense_api import app as app_module
from api.claimsense_api import auth as api_auth_module
from auth import obo
from auth.entra import EntraVerifier
from tests.jwt_fixture import CONFIG, resolver, user_token


class FakeEntra:
    def __init__(self, expires_in=3600, fail=False):
        self.calls, self.expires_in, self.fail = [], expires_in, fail

    def acquire_token_on_behalf_of(self, user_assertion, scopes):
        self.calls.append((user_assertion, scopes[0]))
        if self.fail:
            return {"error": "invalid_grant", "error_description": "AADSTS65001: consent"}
        result = {"access_token": f"mcp-token-{len(self.calls)}"}
        return result if self.expires_in is None else {**result, "expires_in": self.expires_in}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def exchanger(**kw):
    entra, clock = FakeEntra(**kw), Clock()
    return obo.OboExchanger(CONFIG, app=entra, clock=clock), entra, clock


def test_the_same_user_token_is_exchanged_once():
    exchange, entra, _ = exchanger()
    assert {exchange("alice-token") for _ in range(5)} == {"mcp-token-1"} and len(entra.calls) == 1


def test_one_user_never_gets_anothers_token():
    exchange, entra, _ = exchanger()
    alice, bob = exchange("alice-token"), exchange("bob-token")
    assert alice != bob and (exchange("alice-token"), exchange("bob-token")) == (alice, bob)
    assert exchange("alice-token ") not in (alice, bob)          # any other token, even one character off


def test_write_tokens_are_never_cached_and_never_come_from_the_read_cache():
    exchange, entra, _ = exchanger()
    read = exchange("alice-token")
    first, second = exchange("alice-token", "decide"), exchange("alice-token", "decide")
    assert len({read, first, second}) == 3 and len(entra.calls) == 3
    assert entra.calls[1][1].endswith("/Decide") and exchange("alice-token") == read


def test_it_is_used_until_one_minute_before_expiry():
    exchange, entra, clock = exchanger(expires_in=3600)
    exchange("t")
    clock.now += 3539
    assert exchange("t") == "mcp-token-1"
    clock.now += 2
    assert exchange("t") == "mcp-token-2"


@pytest.mark.parametrize("expires_in", [None, 0, 60])
def test_an_unknown_or_too_short_lifetime_is_not_cached(expires_in):
    exchange, entra, _ = exchanger(expires_in=expires_in)
    exchange("t"), exchange("t")
    assert len(entra.calls) == 2 and not exchange._cache


def test_a_failed_exchange_is_not_cached_and_the_next_one_retries():
    exchange, entra, _ = exchanger(fail=True)
    for _ in range(2):
        with pytest.raises(obo.OboError, match="AADSTS65001"):
            exchange("t")
    entra.fail = False
    assert exchange("t") == "mcp-token-3"


def test_the_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(obo, "MAX_CACHED", 3)
    exchange, entra, clock = exchanger()
    for n in range(10):
        exchange(f"user-{n}")
    assert len(exchange._cache) == 3
    exchange("user-9"), exchange("user-0")                       # newest kept, oldest dropped
    assert len(entra.calls) == 11
    clock.now += 10_000                                          # all expired: they make room together
    exchange("later")
    assert len(exchange._cache) == 1


def test_many_requests_at_once_are_safe():
    exchange, entra, _ = exchanger()
    with ThreadPoolExecutor(10) as threads:
        got = list(threads.map(lambda n: (n % 5, exchange(f"user-{n % 5}")), range(100)))
    assert all(token.startswith("mcp-token-") for _, token in got) and len(exchange._cache) == 5
    assert all(exchange(f"user-{n}") == exchange(f"user-{n}") for n in range(5))


def test_no_token_reaches_the_log_or_the_repr(caplog):
    caplog.set_level(logging.DEBUG)
    exchange, _, _ = exchanger()
    exchange("secret-user-token"), exchange("secret-user-token")
    assert "secret-user-token" not in caplog.text + repr(exchange) + repr(vars(exchange))
    assert "mcp-token" not in caplog.text + repr(exchange)


def test_a_cached_entry_does_not_let_an_expired_user_token_in(monkeypatch):
    exchange, entra, _ = exchanger()
    expired = user_token("alice", expires_in=-3600)
    exchange(expired)                                            # as if cached while it was still valid
    setup = api_auth_module.ApiAuth(CONFIG, EntraVerifier(CONFIG, CONFIG.api_client_id, resolver), exchange)
    monkeypatch.setattr(api_auth_module, "audit", lambda *a, **k: None)
    app_module.app.dependency_overrides[api_auth_module.api_auth] = lambda: setup
    try:
        response = TestClient(app_module.app).get("/me", headers={"Authorization": f"Bearer {expired}"})
    finally:
        app_module.app.dependency_overrides.pop(api_auth_module.api_auth)
    assert response.status_code == 401 and len(entra.calls) == 1
