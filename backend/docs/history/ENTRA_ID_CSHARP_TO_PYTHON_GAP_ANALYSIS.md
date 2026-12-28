# Entra ID: C# implementation vs Python implementation (gap analysis)

Labels used throughout: **VERIFIED** = read in code (file:line given); **ASSUMPTION** = not verifiable from code, stated so you can confirm;
**RECOMMENDATION** = my proposal; **IMPLEMENTED** = built and tested in the Python project (section 9 is the final status).

## 0. How this was investigated (and what was deliberately not read)

* C# project: `Nexus_Backend/` (sibling of `nexus/`). I read its **source code** (`*.cs`), its `README.md`, `CODE_REVIEW_AND_MAF_GAPS.md` and its tests.
* I did **not** open any `appsettings*.json`, connection string, user-secrets file or the C# database. This follows your standing instruction not to read
  the C# connection string/appsettings. Consequence: the **actual tenant id, client ids and audience value are not known to me**; configuration *keys* were
  derived from the code that reads them. Section 8 lists the values you must supply.
* No C# code was run, no C# database was touched.

## 1. C# architecture (VERIFIED)

```
HTTP request
  -> UseExceptionHandler / UseStatusCodePages (401 -> problem+json code auth.required, 403 -> auth.forbidden)   Program.cs:235-251
  -> UseSwagger / UseSwaggerUI at /swagger                                                                     Program.cs:254-260
  -> UseCors("AllowAll")  (explicit origins from Realtime:AllowedOrigins, credentials allowed)                 Program.cs:262, 63-69
  -> UseAuthentication   (JwtBearer scheme "EntraBearer"; Development adds two more schemes, see 1.3)          Program.cs:264, 168-228
  -> UserApprovalMiddleware  (DB user record, approval status, admin, permissions, project assignment)         UserApprovalMiddleware.cs:15-107
  -> UseAuthorization   (only a fallback policy: RequireAuthenticatedUser)                                     Program.cs:230-232, 266
  -> controllers  (attributes: [Authorize], [AllowPendingApproval], [RequireAdministrator],
                   [RequirePermission("x")], [RequirePermissionFromAnyProject("x")])                           Hosting/*EndpointAttributes.cs
```

### 1.1 Configuration keys (VERIFIED, derived from code; example values are DUMMY)

| Key (IConfiguration path) | Read at | Meaning | Dummy example |
|---|---|---|---|
| `Authentication:Authority` | EntraConfiguration.cs:25 | OIDC authority; JwtBearer discovers metadata + JWKS from it | `https://login.microsoftonline.com/<tenant-id>/v2.0` |
| `Authentication:Audience` | EntraConfiguration.cs:26 | the `aud` the API requires | `api://<api-app-id>` |
| `Authentication:TenantId` | EntraConfiguration.cs:28, Program.cs:173 | builds the two valid issuers (below) | `<tenant-id>` |
| `Authentication:AcceptedAudiences` (array) | EntraConfiguration.cs:29-35 | extra accepted `aud` values | `["<api-app-id>"]` |
| `Authentication:RequireHttpsMetadata` | EntraConfiguration.cs:27 | default **true** | `true` |
| `Authentication:Entra:ClientId / ClientSecret / AuthorizationEndpoint / TokenEndpoint / RedirectUri / Scopes` | MiddlewareExtensions.cs:85-93 | used ONLY by the backend-brokered browser login (`/auth/login`, `/auth/callback`); `Scopes` defaults to `openid profile email` | all dummy |
| `Authentication:SigningKey`, `ExpirationMinutes` | MiddlewareExtensions.cs:43-46 | the **development** self-signed JWT; default key is hard-coded in source | (do not use) |
| `Authorization:AdminEmails` (array) | AdminIdentityOptions.cs:6 | e-mail addresses treated as administrators | (do not migrate) |
| `KeyVault:VaultUri` | ServiceRegistrationExtensions.cs:62-63, KeyVaultApiKeySecretStore.cs:13-20 | Azure Key Vault for API keys/credentials (NOT for Entra settings) | `https://<vault>.vault.azure.net/` |

Sources of configuration (VERIFIED): the standard .NET `IConfiguration` plus `AddUserSecrets` (Program.cs:22). The README (L15) says the Entra
`ClientSecret` is held in `dotnet user-secrets` locally and in App Service application settings in Azure. **Key Vault is not used for Entra settings.**
`DefaultAzureCredential` (which covers managed identity in Azure) is used only to reach Key Vault (KeyVaultApiKeySecretStore.cs:19).
`CODE_REVIEW_AND_MAF_GAPS.md` L60-70 records that the C# repo's own audit found secrets (incl. the Entra client secret) committed in `appsettings*.json`
(I did not open those files; I am quoting your repo's own review).

### 1.2 Token validation, production path (VERIFIED, EntraConfiguration.ConfigureEntra, EntraConfiguration.cs:22-61)

| Check | C# behaviour | Line |
|---|---|---|
| Signature | standard JwtBearer with OIDC metadata/JWKS discovered from `Authority` | 25 (+framework) |
| Issuer | `ValidateIssuer = true`; if `TenantId` set, valid issuers are exactly `https://sts.windows.net/{tid}/` (v1) and `https://login.microsoftonline.com/{tid}/v2.0` (v2) | 37-47 |
| Audience | `ValidateAudience = true`; `Audience` plus optional `AcceptedAudiences` | 26, 29-35, 48 |
| Lifetime | `ValidateLifetime = true`; clock skew is the **.NET default of 5 minutes** (not set in this repo: *framework default, ASSUMPTION about the library version*) | 49 |
| Metadata over HTTPS | `RequireHttpsMetadata` default true | 27 |
| Scope / app role | **not checked.** `RoleClaimType = "roles"` only maps the claim; no `scp`/role requirement exists anywhere (searched `IsInRole`, `RequireRole`, `scp`, `access_as_user`: no use in `src`) | 50 |
| Tenant | only implicitly via the issuer list (no separate `tid` check) | 38-47 |
| Algorithms | framework defaults (the .NET handler rejects `none`; no explicit allow-list in repo: *ASSUMPTION about library defaults*) | - |

README L13 (VERIFIED, documentation): "The API scope is `api://<app-guid>/access_as_user`. The MAUI client must request that scope; **a Graph token with
`aud=00000003-0000-0000-c000-000000000000` cannot authenticate this API.**" The app guid is in that README line; confirm it is the API app registration you
want the Python API to reuse (section 8).

### 1.3 Development-only authentication (VERIFIED, Program.cs:175-224, MiddlewareExtensions.cs:17-83): **NOT to be migrated**

When `ASPNETCORE_ENVIRONMENT=Development` three schemes are registered behind a policy scheme `DevelopmentOrBearer`:

1. **`DevelopmentHeader`**: any request carrying `X-Dev-User: <name>` becomes that identity with **no credential at all** (MiddlewareExtensions.cs:23-40).
   `X-Dev-User: dev-admin` is then an administrator (UserApprovalMiddleware.cs:25-45, AuthController.cs:46-50).
2. **`DevelopmentBearer`**: accepts JWTs signed with `Authentication:SigningKey`, whose **default is a hard-coded string in source**
   (MiddlewareExtensions.cs:45), with `ValidateIssuer = false` and `ValidateAudience = false` (lines 53-54).
3. The scheme choice reads the token's issuer **before** validating it (Program.cs:201-203), and falls back to `EntraBearer` on any exception (L208).

Production (any non-Development environment) registers **only** `EntraBearer` (Program.cs:225-228). Risk: one mis-set environment variable turns a deployment
into one where an HTTP header grants administrator. This is the exact thing the migration rules forbid ("do not bypass authentication").

### 1.4 Authentication flow (C#, VERIFIED)

```mermaid
flowchart TD
  A[Client] -->|Authorization: Bearer access token for api://app/access_as_user| B[JwtBearer 'EntraBearer']
  B -->|signature via OIDC metadata JWKS| C{valid?}
  C -->|issuer in v1/v2 list for TenantId, aud in Audience/AcceptedAudiences, not expired| D[ClaimsPrincipal]
  C -->|no| X[401 problem+json code auth.required]
  D --> E[UserApprovalMiddleware]
  subgraph BrowserLogin [Backend-brokered browser login, AuthController.cs:81-189]
    L1[GET /auth/login] -->|server makes state + PKCE verifier, sets cookies, redirects| L2[Microsoft sign-in]
    L2 --> L3[GET /auth/callback?code]
    L3 -->|backend exchanges code WITH ITS CLIENT SECRET| L4[returns the raw token JSON to the caller]
  end
```

### 1.5 Identity mapping, provisioning and user states (VERIFIED)

* **Identity key = `oid` claim**, falling back to the objectidentifier URI claim, then `sub`, then NameIdentifier (UserApprovalMiddleware.ReadUser, L125-131).
  E-mail (`preferred_username`, `email`, `upn`) and display name are optional contact attributes (L132-145). The README (L41) confirms "identifies accounts by the
  stable `oid` or `sub` claim". The identity key does **not** include the issuer or token version.
* **Provisioning**: the first authenticated request on **any** endpoint creates the user row via `RecordSignInAsync` with status `PendingApproval`
  (UserApprovalService.cs:14-53); `last_login_at` is refreshed at most every 5 minutes (L36-37).
* **Administrators**: an e-mail in `Authorization:AdminEmails` **or** the **hard-coded super-administrator e-mail in source**
  (`AdminIdentityOptions.SuperAdministratorEmail`, AdminIdentityOptions.cs:5) **or** the built-in Administrator role
  (UserApprovalService.IsAdministratorAsync L143-148, IsConfiguredAdministrator L157-160). A configured-admin e-mail is auto-approved on first sign-in and the
  super-admin is auto-assigned the Administrator role (L20-26, L46-47, L51-52). `claim e-mail` is therefore an **authorization input**.
* **States**: `PendingApproval` (default), `Approved`, `Rejected`, `Disabled`. Non-approved users get 403 with `approval.pending|rejected|disabled` unless the
  endpoint is `[AllowPendingApproval]` (UserApprovalMiddleware.cs:58-69). Disabling the last admin is refused (UserApprovalService.cs:101).

### 1.6 Authorization flow (C#, VERIFIED, UserApprovalMiddleware.InvokeAsync L15-107)

```mermaid
flowchart TD
  R[authenticated request] --> AN{endpoint AllowAnonymous?} -->|yes| N[next]
  AN -->|no| U[RecordSignInAsync: find/create user by oid]
  U --> S{status Approved? or AllowPendingApproval}
  S -->|no| F1[403 approval.pending/rejected/disabled]
  S -->|yes| AD[isAdministrator = AdminEmails or super-admin e-mail or Administrator role]
  AD --> RA{RequireAdministrator and not admin} -->|yes| F2[403 admin.required]
  RA -->|no| P{RequirePermission / FromAnyProject and not admin}
  P -->|missing permission, '*' wildcard satisfies| F3[403 permission.required]
  P -->|ok| PA{route has projectId and not admin}
  PA -->|not assigned to project| F4[403 project.not_assigned]
  PA -->|ok| N
```

Administrators bypass project assignment and permission checks entirely (L72-76, L80, L98). The permission set can contain the wildcard `"*"` (L87).

### 1.7 Other C# surface relevant to auth (VERIFIED)

* `GET /auth/status` (AuthController.cs:42-79): approval state, projects, roles, effective permissions; `[AllowPendingApproval]`.
* `GET /auth/rag-api-key` (L24-40): returns a Key Vault secret to **any authenticated user**. (Not an Entra feature; flagged as a risk, not migrated.)
* SignalR hub token via `?access_token=` query string (EntraConfiguration.cs:52-60, Program.cs:269).
* Swagger: a plain **HTTP bearer** scheme where you paste an Entra access token (Program.cs:89-103). No OAuth flow is configured in Swagger.

## 2. Current Python implementation (VERIFIED, before this change)

| Area | Behaviour | File |
|---|---|---|
| Validation | PyJWT, **RS256 only**, `alg` pre-checked (`none`/HS256 rejected), `exp/iss/aud` required, 30 s leeway | `infrastructure/auth/jwt_validator.py` |
| Issuer | `ENTRA_ISSUER` (comma-separated) must be set **by hand** | `core/config.py` |
| Audience | one value (`ENTRA_AUDIENCE`) | same |
| Tenant | `tid` must be in `ENTRA_TENANT_ALLOWLIST` (stronger than C#) | same |
| Scope/role | requires `scp` contains `access_as_user` **or any** `roles` value (an app token with any role passes) | same |
| JWKS | `ENTRA_JWKS_URL` must be set by hand; no OIDC metadata discovery; `PyJWKClient("")` raises at **startup** | same + `api/main.py` |
| Identity | key = `(issuer, oid or sub)`; e-mail only a contact attribute (and currently not stored) | `api/deps.py`, `api/routers/me.py` |
| Provisioning | JIT only in `GET /api/v1/me` (status `pending`); other endpoints refuse unknown identities with 403 `user.pending_approval` | `me.py`, `deps.py` |
| Authorization | membership-first RBAC: 404 for non-members, 403 for a missing permission, **no administrator bypass**, system roles separate | `deps.py`, `rbac_service.py` |
| Admin creation | only the audited CLI `nexus admin bootstrap --issuer --subject [--tenant]` (by oid, never e-mail) | `cli.py` |
| Unauthenticated | 401 problem+json + `WWW-Authenticate: Bearer`; generic detail | `api/errors.py` |
| Local dev | `AUTH_MODE=local-dev` is **only a guard** (refused in staging/production); there is no dev identity, no dev token issuer | `core/config.py` |
| Swagger | `/api/v1/docs` exists but **no security scheme is declared**, so there is no Authorize button; the OAuth redirect route is `/docs/oauth2-redirect` while the docs live under `/api/v1` (mismatch); ReDoc disabled; docs only in `local`/`test` | `api/main.py` |
| Startup with empty Entra config | **crashes** with `PyJWKClientError` (verified by running the constructors) | `main.py` lifespan |

## 3. Feature-by-feature comparison

| Feature | C# | Python before | Gap / difference | Decision |
|---|---|---|---|---|
| Signature + JWKS discovery | OIDC metadata from Authority | manual JWKS URL | **missing discovery** | implement (OIDC discovery, lazy, host-pinned) |
| Issuer v1 + v2 forms from tenant id | derived from `TenantId` | manual list | **missing derivation** | implement (derive per allowed tenant) |
| Audience list | `Audience` + `AcceptedAudiences` | single | **missing** | implement (comma-separated list); reject the Graph audience |
| Tenant check | via issuer | issuer **and** `tid` allow-list | Python stronger | keep |
| Scope `access_as_user` | not enforced | enforced (or any role) | Python stricter; "any role passes" is too loose | keep scope (configurable name); require **configured** app roles, default none |
| Clock skew | 5 min (.NET default) | 30 s | Python stricter | keep 30 s |
| Dev header / dev JWT | present in Development | absent | C# risk | **do not migrate** |
| Identity key | `oid` only | `(issuer, oid)` | **v1 vs v2 token = two different users in Python** | canonicalise issuer per tenant (no schema change) |
| E-mail claim | `preferred_username`/`email`/`upn` | `preferred_username`/`email` | `upn` missing (v1 tokens) | add `upn` as contact attribute only |
| JIT provisioning | any endpoint | `/me` only | different, Python is more explicit | keep; document "call `GET /api/v1/me` first" |
| Admin determination | e-mail list + hard-coded super-admin + role | role only, CLI bootstrap by oid | C# is authorization-by-unverified-claim | **do not migrate** |
| Admin bypass of project checks | yes | no | by design (audit R-03/E-class) | keep Python |
| Non-member response | 403 `project.not_assigned` | 404 | Python hides existence | keep |
| Wildcard `*` permission | yes | no | by design | keep |
| 401/403 problem bodies | `code` field | `code` field | equivalent | keep |
| Backend-brokered `/auth/login` + `/auth/callback` | yes (server holds secret, returns token JSON) | no | token proxy | **do not migrate**; clients use MSAL PKCE directly |
| `/auth/status` | yes | `/me` | equivalent | keep `/me` |
| `/auth/rag-api-key` | yes | no | hands a vault secret to any user | **do not migrate** |
| Token in query string (SignalR) | yes | no | tokens in URLs leak to logs | **do not migrate** |
| Swagger security | HTTP bearer paste | none (no Authorize button) | **missing** | implement bearer; optional OAuth2 code+PKCE for a public client |
| Fail-closed on missing config | partly (`throw` for some keys) | crash at startup, unhelpful | **needs clear validation** | implement |

## 4. Missing functionality in Python (what is implemented in section 9)

1. OIDC metadata discovery (and a derived default for a single tenant).
2. Issuer derivation (v1 + v2) and audience lists; refusal of the Graph audience.
3. Canonical issuer per tenant so v1/v2 tokens of one person are one identity.
4. Scope name configurable; app-role path requires an explicit allow-list.
5. `upn` contact fallback.
6. Clear, field-named configuration errors; production fails closed; non-production starts but rejects every authenticated call until configured.
7. Swagger: bearer security scheme, optional OAuth2 authorization-code+PKCE, matching redirect URL.

## 5. Security risks and migration considerations

* **R1 (C#)**: development header / default signing key (section 1.3): not migrated; Python has no dev identity.
* **R2 (C#)**: administrator by e-mail (including one hard-coded in source). E-mail claims are not a verified, immutable identity across tenants. Python keeps role + oid.
* **R3 (C#)**: backend returns raw tokens from `/auth/callback`; `/auth/rag-api-key`; tokens in URLs. Not migrated.
* **R4 (migration)**: `(issuer, oid)` identity vs C# `oid` identity. ETL (out of scope until approved) must map C# `Subject` (= oid) to `(canonical issuer, oid)`.
* **R5 (migration)**: **audience accepts only your API's own tokens.** Never accept the Microsoft Graph audience (`00000003-0000-0000-c000-000000000000`); C# README says it cannot
  authenticate. The C# `AcceptedAudiences` key exists and could have been used to widen this; the Python equivalent refuses that audience at configuration time.
* **R6 (migration)**: JWKS/metadata are fetched from a configured Microsoft host (not user input). They are not routed through the SSRF egress policy by design (fixed
  trusted hosts); the discovered `jwks_uri` host is checked against the authority's host.
* **R7**: the first administrator must be created with the exact **canonical** issuer and the user's `oid` (section 8).
* **R8**: Entra tokens issued with `accessTokenAcceptedVersion` null/1 carry `aud=api://<id>` and a v1 issuer; version 2 tokens carry `aud=<id>` and a v2 issuer: accept both forms.

## 6. Recommended Python design (RECOMMENDATION; built, see section 9)

```
ENTRA_TENANT_ALLOWLIST  (GUIDs)  --derive-->  issuers: https://login.microsoftonline.com/{tid}/v2.0  and  https://sts.windows.net/{tid}/
ENTRA_AUDIENCE          (list)    required, Graph audience rejected
ENTRA_AUTHORITY / ENTRA_JWKS_URL  (https)  -> keys via OIDC discovery (lazy, cached, backoff) or an explicit JWKS URL
token -> alg RS256 -> signature -> iss in derived list -> aud in list -> exp/nbf -> tid allowed -> scope (or allowed app role) -> oid|sub
      -> canonical issuer (v1 and v2 of one tenant are the SAME issuer) -> (issuer, oid) -> users/user_identities (unchanged schema)
```

Authorisation is unchanged (existing RBAC): approved user -> membership -> permission; system roles for `/admin`; administrator by role only.

## 7. C# functionality that should not be migrated, and why

| C# feature | Why not |
|---|---|
| `DevelopmentHeader` (`X-Dev-User`) | an unauthenticated header becomes an identity; `dev-admin` is administrator |
| `DevelopmentBearer` with a default signing key in source and no issuer/audience checks | forgeable tokens; a hard-coded key |
| Scheme selection by reading an unverified issuer | decision made before validation; broad `catch` falls through |
| Administrator by e-mail / hard-coded super-admin e-mail | authorization by an unverified, mutable claim; secret-like constant in source |
| `/auth/login` + `/auth/callback` token broker with a client secret | the backend should be a resource server only; secrets and token JSON should not transit it |
| `/auth/rag-api-key` | returns a vault secret to every signed-in user |
| `?access_token=` query tokens | tokens in URLs end up in logs/proxies |
| `AcceptedAudiences` as an open-ended widening list | allowed in Python only as an explicit audience list that can never include the Graph audience |
| Administrator bypass of project checks and `"*"` wildcard | Python's model is deliberately stricter (no admin bypass) |

## 8. Exact configuration values YOU must supply

None of these exist in the repository (I did not read `appsettings`). Placeholders only; replace in your local `.env`.

| `.env` variable | What to put | Where to find it | Required |
|---|---|---|---|
| `ENTRA_TENANT_ALLOWLIST` | your tenant id GUID (several, comma-separated, if more than one) | Entra admin centre > Overview > Tenant ID | **yes** |
| `ENTRA_AUDIENCE` | the API app's audience: normally `api://<api-app-id>` and also the bare `<api-app-id>` (comma-separated) so v1 and v2 tokens both work | the API app registration > Expose an API > Application ID URI. C# README L13 shows the app guid for the existing API registration: **confirm whether Python reuses it** | **yes** |
| `ENTRA_AUTHORITY` | optional; defaults to `https://login.microsoftonline.com/<tenant>/v2.0` when exactly one tenant is configured | same tenant id | only for several tenants or a sovereign cloud |
| `ENTRA_JWKS_URL` | optional override; normally leave empty (discovered) | - | no |
| `ENTRA_REQUIRED_SCOPE` | default `access_as_user` (the scope name in the C# README) | API app > Expose an API > Scopes | no |
| `ENTRA_APP_ROLES` | empty by default (app-only tokens are then rejected); list the exact role values only if a service principal must call the API | API app > App roles | no |
| `ENTRA_SWAGGER_CLIENT_ID` | the application (client) id of a **new public-client registration for Swagger UI** | section below (step 2) | only to use the Swagger Authorize-with-login option |
| `ENTRA_SWAGGER_SCOPES` | `api://<api-app-id>/access_as_user` | the API app registration | with the client id |
| Bootstrap administrator | your `oid` (Entra > Users > your user > Object ID) and the **canonical issuer** `https://login.microsoftonline.com/<tenant-id>/v2.0` | Entra admin centre | **yes** (one-off CLI) |

### Entra app registration steps (RECOMMENDATION, standard Entra configuration; nothing here was run by me)

1. **API app registration** (reuse the existing one that exposes `api://<api-app-id>/access_as_user` if you want existing MAUI/web clients to keep working, or create a new one):
   Expose an API > Application ID URI `api://<api-app-id>`; scope `access_as_user` (admins and users). Manifest: set `accessTokenAcceptedVersion` as needed (the Python
   API accepts both v1 and v2 tokens).
2. **Swagger public client** (new registration, *no client secret*): Authentication > Add a platform > **Single-page application** > redirect URI
   `http://127.0.0.1:8000/api/v1/docs/oauth2-redirect` (exactly; the host/port must match how you open Swagger). API permissions > add the API's
   `access_as_user` delegated permission; grant consent if required. Put its application id in `ENTRA_SWAGGER_CLIENT_ID`.
3. Alternative that needs no registration at all: obtain a token any other way and paste it into Swagger's bearer box (the C# approach).

## 9. Final status (IMPLEMENTED and tested)

### 9.1 What was built (files)

| File | Change |
|---|---|
| `src/nexus/core/config.py` | new settings `ENTRA_AUTHORITY`, `ENTRA_REQUIRED_SCOPE` (default `access_as_user`), `ENTRA_APP_ROLES`, `ENTRA_SWAGGER_CLIENT_ID`, `ENTRA_SWAGGER_SCOPES`; `ENTRA_AUDIENCE` may list several audiences; issuers (v2 + v1) and authority are **derived** from the tenant (as the C# does) unless `ENTRA_ISSUER` is set; validation: tenant entries must be GUIDs (not in `ENVIRONMENT=test`), Microsoft Graph audiences refused, https required for authority/JWKS in staging/production, several tenants need an explicit authority; `ENTRA_ISSUER` is no longer mandatory in staging/production because it is derivable (tenant allow-list, audience and Key Vault URL still are) |
| `src/nexus/infrastructure/auth/entra.py` (new) | `OidcKeyProvider` (lazy OIDC discovery, `jwks_uri` must be https on the authority host or login.microsoftonline.com, failure backoff, fail closed), `UnconfiguredValidator`, `build_validator` |
| `src/nexus/infrastructure/auth/jwt_validator.py` | audience list, configurable scope, **app roles only if allow-listed**, canonical issuer in `Claims`, `upn` contact fallback |
| `src/nexus/api/main.py` | uses `build_validator`; warns (does not crash) when Entra is unconfigured in local/test; OpenAPI bearer scheme + optional OAuth2 authorization-code (PKCE) scheme; per-operation security except `/health/*`; Swagger redirect `/api/v1/docs/oauth2-redirect` |
| `src/nexus/cli.py` | `admin bootstrap` stores the canonical issuer when `--tenant` is given |
| `tests/unit/test_entra.py`, `tests/api/test_entra_e2e.py` (new) | 46 tests; no network |

No schema change, no migration, no change to RBAC/project authorization code.

### 9.2 Authorization differences, C# vs Python (decided before implementing; flagged for your sign-off)

| Topic | C# | Python (now) | Why |
|---|---|---|---|
| Scope / role at the token | none checked | **none by default (C# parity, your decision)**; optional `ENTRA_REQUIRED_SCOPE` hardening: scope or an allow-listed app role | least privilege; Graph or other-API tokens cannot reach this API |
| Any app role suffices | n/a | **no**: only roles in `ENTRA_APP_ROLES` (empty by default) | the previous Python accepted ANY role; tightened |
| Administrator | e-mail list / hard-coded e-mail / role name | only `system_admin` role assigned to an `(issuer, oid)` identity via audited CLI | e-mail is mutable and spoofable |
| Admin bypass of project membership | yes | **no** (404 non-member, 403 missing permission) | deliberate Python design (N-decisions) |
| New user | row created, awaits approval | row created **only** by `GET /api/v1/me` (pending); other endpoints 403 `user.pending_approval` | no side effects from arbitrary routes |
| v1 vs v2 issuer | both accepted (two users possible in C#) | both accepted, stored as **one canonical issuer** | one person must be one user |
| Dev auth | `X-Dev-User` header, default signing key | none in production; `local-dev` mode is refused outside local/test | not migrated |

### 9.3 Behaviour when configuration is missing or invalid

* `production` / `staging`: the process refuses to start (`ConfigurationError` naming only the field).
* `local` / `test` without Entra values: the API starts, health and docs work, **every authenticated call is 401** and a warning is logged. Nothing is bypassed.
* Discovery or key fetch failure at runtime: 401, retried at most every 30 s.

### 9.4 Still your input / not verified against a real tenant

Tenant id, audience, Swagger client id and the bootstrap oid (section 8). Real Entra token acquisition and OIDC discovery have **not** been exercised (no network, no tenant): only the logic and a locally generated key issuer were tested.
