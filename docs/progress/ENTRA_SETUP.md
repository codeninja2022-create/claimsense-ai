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

## Hardening
The API requires the user token's `azp` to equal `ENTRA_WEB_CLIENT_ID`, so only the claimsense-web app can call it (a token from any other app, or with no `azp`, is 401; if `ENTRA_WEB_CLIENT_ID` is unset nobody passes). MCP separately requires `azp` = the API app.

## Live check
`pip install msal python-dotenv && python scripts/entra_spike.py` signs in by device code and does one on-behalf-of exchange. Result 2026-12-27: alice passed (v2 issuer, `aud` = API client id, `scp` claims, `roles` ["adjuster"]; OBO token `aud` = MCP client id, `azp` = API client id, same `oid`, `roles` ["adjuster"]); token lifetime about 84 minutes; the OBO result includes a refresh token. **sam (senior_adjuster) also passed**, all 11 checklist lines PASS. User token: `roles` ["senior-adjuster"] (hyphen, on the API app), `scp` claims, `aud` = API client id, `azp` = the web app. OBO token: `roles` ["senior_adjuster"] (underscore, on the MCP app), `scp` Read, `aud` = MCP client id, `azp` = API client id, same `oid`. Lifetimes: user token 5160 s (86 min), OBO 4475 s (75 min); refresh token present on the OBO result. **Finding:** the two app registrations spell the role differently, so role matching now treats `-` as `_` (test added). Cleaner fix in the portal: make the API app's role value `senior_adjuster` too.

## Single-page app redirect URI (Module 8)

`claimsense-web` → Authentication → Single-page application has exactly one local redirect URI:
`http://localhost:5173`. Entra rejects `http://127.0.0.1:5173` (only https or `http://localhost` is allowed),
so open the frontend at `http://localhost:5173`, never at 127.0.0.1. `frontend/vite.config.ts` pins
`host: "localhost"` and `strictPort: true`, and the MSAL `redirectUri` in the frontend (step 8.8) must be
`http://localhost:5173`. Add the deployed https URL in Module 12.

## Running the UI with Microsoft sign-in (Module 8.8)

1. `frontend/.env.local` (gitignored; copy names from `frontend/.env.example`): `VITE_ENTRA_TENANT_ID`, `VITE_ENTRA_WEB_CLIENT_ID`, `VITE_ENTRA_API_CLIENT_ID`. Leave `VITE_AUTH_MODE` empty.
2. Backend in a real posture: `APP_ENV=prod`, the `ENTRA_*` values in `.env`, MCP server on port 8100 and the API on port 8000 (both from `.env`/compose; never `setx`).
3. `cd frontend && npm run dev`, then open **http://localhost:5173** (not 127.0.0.1). "Sign in with Microsoft" redirects to Entra and back.
4. For the old development user picker: `VITE_AUTH_MODE=dev` with `npm run dev` and the API in `APP_ENV=local`. A production build never shows the picker.

## Before the live Module 8 check (`scripts/live_m8.py`)

```
docker compose up -d postgres     # the compose service is named `postgres` (or: make db-up)
python -m db.migrate              # or: make migrate. Applies 0008 and 0009; the script stops with a clear message if they are missing
python -m scripts.live_m8         # add --mock to skip the model; add --reset to repeat the run on the same claim
```
Run the script as a module (`python -m scripts.live_m8`) from the repository root. It changes `claim_status` for the chosen claim in your dev database; decisions cannot be edited or deleted, so a repeat needs `--reset` (dev only, uses the database owner).
