# Entra ID setup (Module 7)

What was set up in the Entra portal, recorded without IDs. Real values live in your local `.env`.

| App registration | Type | Exposes | Permissions |
|---|---|---|---|
| `claimsense-mcp` | API | scope `Read` (named with a capital R in this tenant), 4 app roles | none |
| `claimsense-api` | API plus confidential client | scope `claims`, 4 app roles, a client secret | delegated `Read` on `claimsense-mcp`, admin consent granted |
| `claimsense-web` | public client | none | delegated `claims` on `claimsense-api` |

- Token version 2 on `claimsense-api` and `claimsense-mcp` (`accessTokenAcceptedVersion: 2`), so `iss` is `https://login.microsoftonline.com/<tenant>/v2.0` and `aud` is the app's client id.
- "Allow public client flows" is on for `claimsense-web` (needed only for the device-code spike).
- Test users alice, bob (adjuster), sam (senior_adjuster), siu_sue (siu), audrey (auditor), each assigned on both the API and MCP apps. App role values are mapped to our roles by `ENTRA_ROLE_MAP` (default: identity map for adjuster, senior_adjuster, siu, auditor).

## `.env` names (values never committed)
`ENTRA_TENANT_ID`, `ENTRA_WEB_CLIENT_ID`, `ENTRA_API_CLIENT_ID`, `ENTRA_API_CLIENT_SECRET`, `ENTRA_MCP_CLIENT_ID`. Optional: `ENTRA_MCP_SCOPE` (full scope, default `api://<mcp id>/read`), `ENTRA_API_SCOPE`, `ENTRA_ROLE_MAP`, `RECOMMENDATION_MODE` (`mock` default, or `live`).

## Mapping users
Put each test user's object id in `data/supplementary/entra_oids.local.csv` (gitignored):
```
user_id,oid
alice,<object id>
bob,<object id>
sam,<object id>
siu_sue,<object id>
audrey,<object id>
```
then `make ingest` (or `python -m api.claimsense_api.ingest`). `python scripts/entra_spike.py` prints the `oid` of whoever signs in.

## Live check
`pip install msal python-dotenv && python scripts/entra_spike.py` signs in by device code and does one on-behalf-of exchange. Result 2026-12-27: alice passed (v2 issuer, `aud` = API client id, `scp` claims, `roles` ["adjuster"]; OBO token `aud` = MCP client id, `azp` = API client id, same `oid`, `roles` ["adjuster"]); token lifetime about 84 minutes; the OBO result includes a refresh token. **sam's result was not included in the message that approved this build, so it is not recorded here.**
