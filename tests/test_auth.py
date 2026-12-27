"""Token verification matrix (offline: local RSA key, Entra-shaped tokens)."""
from __future__ import annotations

import base64
import json

import pytest

from auth.entra import EntraConfig, EntraVerifier, TokenError
from tests.jwt_fixture import CONFIG, OIDS, OTHER_KEY, make_token, obo_token, resolver, user_token


def api_verifier():
    return EntraVerifier(CONFIG, CONFIG.api_client_id, resolver)


def mcp_verifier():
    return EntraVerifier(CONFIG, CONFIG.mcp_client_id, resolver)


def test_valid_user_token_maps_oid_roles_and_scopes():
    claims = api_verifier().verify(user_token("alice"), required_scope=CONFIG.api_scope_name)
    assert claims.oid == OIDS["alice"] and claims.roles == ("adjuster",) and "claims" in claims.scopes
    assert api_verifier().verify(user_token("sam")).roles == ("senior_adjuster",)


def test_scope_names_compare_case_insensitively_and_come_from_config():
    # the real MCP scope is "Read"; config says Read, code asks for read
    claims = mcp_verifier().verify(obo_token("bob"), required_scope=CONFIG.mcp_scope_name.lower(),
                                   required_azp=CONFIG.api_client_id)
    assert claims.scopes == {"read"} and claims.azp == CONFIG.api_client_id


@pytest.mark.parametrize("token,reason", [
    (lambda: make_token(aud=CONFIG.api_client_id, iss="https://login.microsoftonline.com/other/v2.0"), "wrong issuer"),
    (lambda: make_token(aud=CONFIG.api_client_id, tid="22222222-2222-2222-2222-222222222222"), "wrong tenant"),
    (lambda: make_token(aud=CONFIG.mcp_client_id), "wrong audience"),
    (lambda: make_token(aud=CONFIG.api_client_id, expires_in=-3600), "token expired"),
    (lambda: make_token(aud=CONFIG.api_client_id, key=OTHER_KEY), "bad signature"),
    (lambda: make_token(aud=CONFIG.api_client_id, ver="1.0"), "not a v2 token"),
    (lambda: make_token(aud=CONFIG.api_client_id, oid=None), "no oid"),
    (lambda: "not.a.jwt", "invalid token"),
])
def test_bad_tokens_are_refused(token, reason):
    with pytest.raises(TokenError) as err:
        api_verifier().verify(token())
    assert reason in err.value.reason


def test_alg_none_is_refused():
    seg = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    forged = f"{seg({'alg': 'none', 'typ': 'JWT'})}.{seg({'iss': CONFIG.issuer, 'aud': CONFIG.api_client_id})}."
    with pytest.raises(TokenError):
        api_verifier().verify(forged)


def test_missing_scope_wrong_acting_app_and_unknown_roles():
    with pytest.raises(TokenError, match="missing scope"):
        mcp_verifier().verify(make_token(aud=CONFIG.mcp_client_id, scp="other", azp=CONFIG.api_client_id),
                              required_scope="read")
    with pytest.raises(TokenError, match="wrong acting application"):
        mcp_verifier().verify(make_token(aud=CONFIG.mcp_client_id, scp="Read", azp="someone-else"),
                              required_azp=CONFIG.api_client_id)
    assert mcp_verifier().verify(obo_token("alice", roles=[])).roles == ()                 # no roles: gateway refuses
    assert mcp_verifier().verify(obo_token("alice", roles=["Wizard"])).roles == ()       # unknown app role dropped


def test_role_values_with_hyphens_map_like_underscores():
    # the live tenant's API app gives sam "senior-adjuster"; its MCP app gives "senior_adjuster"
    token = make_token(aud=CONFIG.api_client_id, user="sam", roles=["senior-adjuster"], azp=CONFIG.web_client_id)
    assert api_verifier().verify(token).roles == ("senior_adjuster",)
    assert mcp_verifier().verify(obo_token("sam", roles=["senior_adjuster"])).roles == ("senior_adjuster",)


def test_config_reads_scope_names_and_role_map_from_env(monkeypatch):
    for name, value in {"ENTRA_WEB_CLIENT_ID": "w","ENTRA_TENANT_ID": "t", "ENTRA_API_CLIENT_ID": "a", "ENTRA_MCP_CLIENT_ID": "m",
                        "ENTRA_MCP_SCOPE": "api://m/Read", "ENTRA_ROLE_MAP": "Claims.Adjuster=adjuster"}.items():
        monkeypatch.setenv(name, value)
    config = EntraConfig.from_env()
    assert config.web_client_id == "w" and config.mcp_scope_name == "Read" and config.mcp_scope == "api://m/Read"
    assert config.role_map["claims.adjuster"] == "adjuster"
    assert "ENTRA_API_CLIENT_SECRET" not in repr(config) and "secret" not in repr(config).lower()
    monkeypatch.delenv("ENTRA_TENANT_ID")
    assert EntraConfig.from_env() is None
