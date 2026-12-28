# Microsoft sign-in (Entra ID) for NEXORA

Audience: whoever configures the Entra app registration, deploys the backend/frontend, or debugs sign-in.

## 1. How it works

```
Browser (React SPA, MSAL @azure/msal-browser)                       FastAPI backend (resource server)
  1. "Sign in with Microsoft" -> popup to login.microsoftonline.com/<tenant>
     Authorization Code + PKCE, public client, NO secret
  2. Microsoft redirects the popup back to the app origin; MSAL's redirect bridge hands the code to the main window
  3. MSAL redeems it for an ACCESS token for api://<client-id>/access_as_user (kept in memory only)
  4. Every API call: Authorization: Bearer <access token>  ------------->  5. validate: RS256 signature (Microsoft JWKS via OIDC
                                                                              discovery), iss, aud, exp, nbf, iat, tid, oid, scp, azp
                                                                           6. identity = (tenant issuer, oid) -> users row
                                                                           7. authorization = the app's own RBAC (project membership,
                                                                              roles, permissions) - unchanged
```

* The backend **never** sees a password, never runs an OAuth redirect, never holds a client secret and never issues tokens.
* Signing in with Microsoft only proves *who* the user is. A new user is created as `pending` on the first `GET /api/v1/me` and has
  **no** access until an administrator approves them and assigns project roles. There is no administrator bypass of project checks.

## 2. App registration (create one in your own tenant)

| Field | Value |
|---|---|
| Name | NEXORA |
| Application (client) ID | `<client-id>` |
| Directory (tenant) ID | `<tenant-id>` (your organisation) |
| Object ID | `<object-id>` |
| Supported account types | My organization only (single tenant) |
| Authority | `https://login.microsoftonline.com/<tenant-id>` (v2 endpoints under `/v2.0`) |

One registration serves both the SPA (public client) and the API (resource), so the SPA requests a token for its own exposed scope.

### 2.1 Manual configuration still required in the Entra admin center

These cannot be done from the code.

1. **Authentication > Add a platform > Single-page application.** Redirect URIs:

   | Environment | Redirect URI | Why |
   |---|---|---|
   | Local frontend | `http://localhost:5173` | MSAL uses `window.location.origin`; Vite pins port 5173 (`strictPort`) |
   | Local Swagger UI | `http://localhost:8000/api/v1/docs/oauth2-redirect` | Swagger "Authorize" (local/test only) |
      | Production frontend | `https://<production origin>` | no production frontend deployment exists in the repositories; add it when one does |

   Register them as **Single-page application**, not "Web" (a Web redirect makes MSAL fail with `AADSTS9002326`). Leave
   *Implicit grant* (access tokens and ID tokens) **unchecked** and *Allow public client flows* **No**. Front-channel logout URL: not needed.
2. **Expose an API.** Application ID URI `api://<client-id>`; add scope `access_as_user`
   (who can consent: Admins and users, enabled). Optionally add `<client-id>` itself under
   *Authorized client applications* for that scope so users get no consent prompt.
3. **API permissions.** Add *My APIs > NEXORA > Delegated > access_as_user*, then **Grant admin consent for your organisation**.
   `openid`, `profile` and `offline_access` are requested by MSAL automatically; no Microsoft Graph permission is required.
4. **Manifest (recommended).** `"requestedAccessTokenVersion": 2` (shown as `accessTokenAcceptedVersion` in older manifests) so access
   tokens are v2. The backend accepts both v1 (`aud = api://<id>`, issuer `sts.windows.net/<tid>/`) and v2 (`aud = <id>`) forms and maps
   both to the same user.
5. **Certificates & secrets.** None. Do **not** create a client secret: the SPA uses PKCE and the backend only validates tokens.
6. **Optional hardening (Enterprise applications > NEXORA > Properties).** *Assignment required = Yes*, then assign the users or
   groups who may sign in. This also keeps B2B guest accounts of other organisations out (a guest gets a tenant-issued token, so
   the tenant check alone does not exclude guests).

## 3. Backend configuration (`nexus/.env`; staging/production: App Service settings or Key Vault references)

| Requested name | Setting used here | Value |
|---|---|---|
| `AUTH_PROVIDER=microsoft` | `AUTH_MODE` | `entra` (the existing switch; `local-dev` is refused outside local/test) |
| `MICROSOFT_ACCOUNT_TYPE=single_tenant` | `ENTRA_ACCOUNT_TYPE` | `single_tenant` |
| `MICROSOFT_TENANT_ID` | `ENTRA_TENANT_ALLOWLIST` | `<tenant-id>` |
| `MICROSOFT_AUTHORITY` | `ENTRA_AUTHORITY` | `https://login.microsoftonline.com/<tenant-id>/v2.0` |
| `MICROSOFT_CLIENT_ID` | `ENTRA_AUDIENCE` | `api://<client-id>,<client-id>` |
| `MICROSOFT_CLIENT_ID` | `ENTRA_ALLOWED_CLIENT_IDS` | `<client-id>` (token's `azp`/`appid`) |
| - | `ENTRA_REQUIRED_SCOPE` | `access_as_user` |
| - | `ENTRA_SWAGGER_CLIENT_ID` / `ENTRA_SWAGGER_SCOPES` | the client id / `api://<client-id>/access_as_user` (local only) |
| `MICROSOFT_REDIRECT_URI` | *(frontend only)* | the backend has no redirect URI; see 2.1 |
| - | `CORS_ALLOWED_ORIGINS` | `http://localhost:5173` locally; the deployed frontend origin elsewhere (exact origins, no wildcard) |

The existing variable names were kept (one centralised `Settings` class, `nexus.core.config`) instead of adding a second set of
`MICROSOFT_*` aliases for the same values. Settings refuse to load (field names only, never values) when:
`single_tenant` is configured with zero or several tenants; the tenant is the personal-account tenant `9188040d-…`; the authority is
`/common`, `/organizations`, `/consumers` or names a different tenant; the audience is Microsoft Graph; staging/production lacks the
tenant, audience, Key Vault URL or `CREDENTIAL_ENCRYPTION_KEYS`.

### Token checks (every request)

| Check | Rule | Failure |
|---|---|---|
| Algorithm | RS256 only (rejects `none`, HS256 key confusion) | 401 |
| Signature | key from Microsoft's JWKS, discovered from `ENTRA_AUTHORITY/.well-known/openid-configuration`; `jwks_uri` must be https on the authority host; keys cached, refetched on rotation | 401 |
| Issuer | `https://login.microsoftonline.com/<tid>/v2.0` or `https://sts.windows.net/<tid>/` for the configured tenant | 401 |
| Audience | one of `ENTRA_AUDIENCE` (never Graph) | 401 |
| Lifetime | `exp`, `nbf`, `iat` required; 30 s leeway | 401 |
| Tenant | `tid` must be the configured tenant | 401 |
| Token type | must carry `scp` (delegated) or an allow-listed app role: an ID token cannot call the API | 401 |
| Scope | `scp` contains `access_as_user` | 401 |
| Client | `azp` (v2) / `appid` (v1) in `ENTRA_ALLOWED_CLIENT_IDS` when set | 401 |
| Identity | `oid` required; identity = (canonical issuer of `tid`, `oid`); `sub` and e-mail are never identity keys | 401 |

All failures return the same generic `401 problem+json` (`auth.invalid_token`, or `auth.required` without a token) with
`WWW-Authenticate: Bearer`; no validation detail is disclosed. Only `/health/live` and `/health/ready` are anonymous.

## 4. Frontend configuration (`Nexus_Frontend`)

`VITE_AUTH_MODE=entra`, `VITE_ENTRA_CLIENT_ID=<client-id>`,
`VITE_ENTRA_TENANT_ID=<tenant-id>`,
`VITE_ENTRA_API_SCOPE=api://<client-id>/access_as_user` (public identifiers only).
`.env.dev-api` is set to these values. For the deployed site, set the same three values in the Azure DevOps variable group
(`infra/README.md` section 3).

Behaviour: popup sign-in (Authorization Code + PKCE), tokens in MSAL **memory** cache only (never localStorage/sessionStorage), silent
renewal via `acquireTokenSilent`; when renewal needs interaction the API answers 401 and the user is returned to the sign-in page;
a reload restores the session silently from the Microsoft SSO session. **Sign-out** clears the cached account and tokens and sets a
non-sensitive "signed out" flag so a reload does not silently sign back in; the next sign-in shows the account picker. (It does not end
the user's Microsoft session for other apps in that browser; on shared machines, users should also sign out of Microsoft.)

## 5. Deployment / migration steps

1. Entra admin center: section 2.1 (redirect URIs, exposed scope, admin consent).
2. Backend settings: section 3 plus `CREDENTIAL_ENCRYPTION_KEYS` (docs/CREDENTIAL_ENCRYPTION.md) from a secret manager.
3. Database: `alembic upgrade head` (revision 0005; guarded, approved target only).
4. Deploy/restart the API and worker.
5. First administrator (if none): sign in once, `GET /api/v1/me` (creates the pending user), then
   `nexus admin bootstrap --issuer https://login.microsoftonline.com/<tenant-id>/v2.0 --subject <your oid> --tenant <tenant-id>`.
   Existing users keep working after the switch to this app registration: `oid` and tenant do not depend on the application.
6. Enter LLM provider keys through the LLM Configuration API (docs/ANTHROPIC_VALIDATION.md section 6).
7. Frontend: deploy with the new `VITE_ENTRA_*` values; add the site origin to `CORS_ALLOWED_ORIGINS`.

Rollback: the frontend can be pointed back at the previous app registration by restoring the three `VITE_ENTRA_*` values; the backend's
`ENTRA_AUDIENCE` must then list that registration instead.

## 6. Troubleshooting

| Symptom | Cause |
|---|---|
| `AADSTS50011` redirect URI mismatch | origin not registered, or registered under "Web" instead of "Single-page application" |
| `AADSTS9002326` | redirect URI registered as "Web" |
| `AADSTS65001` consent required | admin consent for `access_as_user` not granted |
| `AADSTS50020` / user from another tenant | expected: single tenant only |
| API 401 right after a successful sign-in | token audience is not `ENTRA_AUDIENCE` (e.g. a Graph token or the old app id), scope missing, or client id not in `ENTRA_ALLOWED_CLIENT_IDS` |
| API 403 `user.pending_approval` | signed in, but not yet approved by an administrator (authorization is separate from authentication) |
