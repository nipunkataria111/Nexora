# Security Test Report

Updated 2026-11-23. Only controls with an executed automated test are listed as Verified. Test counts are from `uv run pytest`.

| Control | Test | Result |
|---|---|---|
| Missing/malformed Authorization header → 401 `auth.required` | `tests/api/test_authn_matrix.py` | Verified |
| Expired, not-yet-valid, wrong issuer, wrong audience, wrong tenant, missing tenant, missing scope, missing exp, missing subject → 401 (on 2 routes each) | same | Verified |
| Tampered signature, token signed by a foreign key → 401 | same | Verified |
| `alg=none` and HS256 key-confusion (signed with the public key) → 401 | same | Verified |
| Error bodies leak no internals (no traceback/JWT text); unhandled exception → sanitised 500 with trace id only | `test_authn_matrix.py`, `test_api_basics.py` | Verified |
| Every OpenAPI operation requires a token (generated sweep) | `test_api_basics.py::test_unauthenticated_sweep...` | Verified (3 operations exist so far) |
| Cross-project access → 404 (not 403); non-member cannot distinguish existing / missing / malformed project ids | `tests/api/test_authz_isolation.py` | Verified |
| Suspended member treated as non-member; member lacking permission → 403 `permission.required` | same | Verified |
| No implicit admin bypass: system_admin without membership gets 404 on a project; project_admin cannot use system endpoints | same | Verified |
| Pending users blocked everywhere except `GET /me`; authn dependency performs no writes; JIT provisioning idempotent | same | Verified |
| Permission catalogue has no wildcard | `test_authz_isolation.py`, `test_seed_and_offline_migration.py` | Verified |
| Security headers, request-id, 413 body limit, CORS deny-by-default and allow-list only, docs/OpenAPI hidden outside local/test | `test_api_basics.py` | Verified |
| Checkpoint tampering and wrong HMAC key rejected before deserialisation | `tests/integration/test_s02_checkpoints.py` | Verified |
| Unreviewed/inactive/deleted skill content never reaches the model; skills grant no tools; script tool removed | `tests/maf/test_s08_skills.py`, `test_skill_loader_live.py` | Verified |
| Governance denial via MiddlewareTermination; plain-exception pitfall documented | `tests/maf/test_s06_middleware_termination.py` | Verified |
| Budget cannot be exceeded under concurrency; usage never fabricated | `tests/integration/test_budget_*` | Verified |
| Config: no wildcard CORS, no local-dev auth in production, password never in repr/URL/log | `tests/unit/test_config_and_guard.py` | Verified |
| Migration target guard rejects any other host/port/db/user | same | Verified |
| `user:approve` holder cannot make an administrator (needs `system_admin:grant`) — RBAC criterion 2 | `tests/api/test_rbac_escalation.py` | Verified |
| `role:manage` holder cannot create/edit a role with permissions they lack (system and project scope); privileged holder can; scope mismatch / unknown permission → 422 — criterion 3 | same | Verified |
| Role assigner cannot assign a role exceeding their own project permissions; cannot assign across projects or to non-members | same | Verified |
| Last project admin / last system admin cannot be removed or disabled — criterion 8 | same | Verified |
| Concurrent removal/disable race: exactly one wins, one administrator remains. Deterministic interleaving; **mutation-checked** (all 3 race tests fail when the locks are removed) | same (`test_service_race_*`) | Verified |
| User state machine (rejected terminal, approve-after-approve 409); disabled user is blocked immediately | same | Verified |
| Built-in roles immutable over API; role PATCH needs If-Match (428-class → 412 here), stale ETag → 412; duplicate name 409; in-use role cannot be deleted | same | Verified |
| Privileged operations write audit rows with actor, request id, outcome; audit table rejects UPDATE/DELETE | same | Verified |
| First admin only via CLI by immutable subject; idempotent; audited; e-mail subject refused | same | Verified |

Note: the first version of the race tests passed even with the locks removed (they never interleaved). They were rewritten with a barrier after the locks and tests were mutation-checked; plain `asyncio.gather` of fast calls is not evidence of race safety.
| EgressPolicy (SSRF): https-only, default-deny host allow-list, userinfo/backslash/suffix/prefix host tricks, non-standard ports, IP-literal and encoded-IP hosts (decimal/hex/octal), internal names, wildcard semantics | `tests/security/test_egress.py` (90 tests) | Verified |
| Private/loopback/link-local/**cloud-metadata**/CGNAT/multicast/reserved and IPv4-mapped/6to4/Teredo/NAT64 resolutions denied; any bad record among several denies | same | Verified |
| DNS rebinding: resolved once, connection pinned to the validated IP, Host/SNI keep the original name | same | Verified |
| Redirects off by default; each hop re-validated (metadata, private, file://, http downgrade, non-allow-listed); credentials stripped on cross-host hop; loop bounded | same | Verified |
| Response size cap, total timeout, DNS timeout; errors carry a reason category only (no IP/URL/path/query) | same | Verified |
| Loopback-http exception is local/test only, never a downgrade for other hosts; `localhost` resolving elsewhere denied; real-socket round trip incl. redirect-to-metadata blocked | same + `test_config_and_guard.py` | Verified |

Mutation check (7 deliberate bugs applied one at a time): private ranges allowed, no IP pinning, allow-list ignored, no size cap, userinfo allowed, redirects not re-validated, loopback exception too broad. All 7 are now detected by the suite; the last one initially SURVIVED and a missing test was added.
| LLM API key is write-only: absent from every response, DB tables (configs, secret refs, models, this config's audit rows), logs and validation-error bodies; stored only in the SecretStore under `llm-<id>` | `tests/api/test_llm_configurations.py` | Verified |
| Create/update re-validate `baseUrl` through EgressPolicy (http, metadata IP, non-allow-listed host, userinfo, allow-listed host resolving to a private IP all → 422 `egress.denied`); nothing is left behind (no secret, no row) on rejection or duplicate name | same | Verified |
| Credential-like `additionalHeaders` rejected (stored as plain JSON); unsupported providers (ollama/foundry) and missing Azure `modelsPath` → 422 | same | Verified |
| Key rotation overwrites the stored secret and old value is gone; delete removes secret + reference and is blocked (409) while agents use the config | same | Verified |
| Connection test returns only ok/latency/status class (no upstream body or headers), never follows redirects, reports timeouts without detail; provider-specific auth headers/paths (OpenAI-compatible, Anthropic, Azure) | same | Verified |
| Model discovery stores ids only: capabilities never guessed, admin-set capabilities not overwritten, idempotent; provider 5xx / non-JSON / wrong-shape / >1000 models → 502 with no upstream detail | same | Verified |
| Only system `llm_configuration:read/manage` holders can use the API (members, project admins, outsiders, user admins → 403) | same | Verified |
| SecretStore adapters: invalid/traversal names rejected, file store 0600/0700 and refused outside local/test, Key Vault errors mapped without vendor detail | `tests/unit/test_secret_stores.py` | Verified (Key Vault adapter against a FAKE client only) |

Mutation check of the LLM suite (8 deliberate bugs: skip egress validation on create / update, allow credential headers, leak upstream body in test result, leave secret after delete, ignore rotation, overwrite admin capabilities on refresh, write the key into audit details): all 8 detected.

Known residue: that last mutant wrote the FAKE test key `sk-test-SUPERSECRET-123456` into one append-only audit row (id 406) in the dev database; it cannot be deleted by design. It is not a real credential.
| Tool definitions: only kinds with an executor accepted (rest); JSON Schema must be valid 2020-12, `type: object`, size-capped, no remote `$ref` / `$id` / foreign dialect; effect external/destructive forces `requiresApproval`; retries require idempotency + delay; timeout and retries are REQUIRED (no hidden defaults) and timeout is capped by the egress ceiling; save-time egress check on `target` | `tests/api/test_tools_api.py` | Verified |
| Secret refs: value write-only (absent from responses, tables, audit rows), stored only in the SecretStore; creating/deleting needs `secret:manage` (new, migration 0003), listing and attaching need `secret:use`; a tool can only use a secret from its own project; secret deletion blocked while in use; soft-deleted tools release their secret | same | Verified |
| Tool/secret APIs: member-only (404 for outsiders and other projects), 403 without permission, IDOR tests at API and service level, If-Match concurrency, unique names per project, audited without secret values | same | Verified |
| REST executor: arguments validated against the schema BEFORE any network call (values never echoed); oversized arguments rejected; Bearer secret sent but echoed secret redacted from results; non-2xx upstream bodies never returned; retries only for idempotent tools, bounded and capped backoff, never for 4xx; timeout narrows only; timeout marks outcome unknown (no repeat for non-idempotent); egress policy re-applied at call time (DNS changed after save); redirects not followed; response and output caps | `tests/unit/test_tool_executor.py` (27) | Verified |

Mutation check of the tool layer (14 deliberate bugs): executor skips argument validation, retries non-idempotent calls, no secret redaction, returns upstream error body, no egress validation on create, secret-ref project not checked, `secret:use` not required, external effect without approval, `get_tool` ignores project (IDOR), remote `$ref` allowed, retries without idempotency, kind check removed, list ignores project, soft delete keeps the secret. All 14 detected. (A first harness run was invalid because two backups shared a filename; it was redone.)

## Not yet tested / not implemented (do not treat as covered)
Tool authorization middleware (checks 1-7) and `tool_invocations` accounting (executor exists but is not yet wired to agents), MCP/native tools, Key Vault adapter against a real vault, SQL-injection suite, prompt-injection suite, upload attacks (zip bombs, MIME), rate limiting, API-key lifecycle, audit rows for DENIED attempts (only successful privileged changes are audited), authorization-epoch cache invalidation, JWKS rotation/outage behaviour against a real endpoint, secret-redaction pipeline, dependency/secret/container scanning in CI, tool authorization middleware (checks 1-7), human-request RBAC. The unauthenticated sweep currently covers only 3 routes because the other routers are not built.

## Tool authorization middleware
Verified by live tests + mutation: not-mapped (incl. mapped to another agent / another project), disabled/deleted, principal
role removed / membership suspended / user disabled / project deleted / role lacks `tool:execute`, secret missing in store,
endpoint changed to a blocked host (no upstream call), run and agent budget exhaustion, approval-required tool not run,
replay handling, no arguments or secrets in audit rows. Found and fixed during testing: a missing secret raised a plain
exception (loop would have continued) - now any store failure is a denial.

## Static analysis and dependency scan — 2026-11-25
* bandit over `src` (11,093 LOC): 0 high, 0 low, 23 medium B608 (all reviewed; none interpolate user input; baselined so any NEW finding
  fails the scan; proven by injecting an f-string SQL statement).
* pip-audit: 108 packages, no known vulnerabilities (advisory database queried 2026-11-25; re-run before every release).
* Admin APIs (projects/members/directory): injection payloads in search, cross-project IDs, escalation attempts, secret leakage:
  13 tests in `tests/api/test_admin_api_security.py`.
* Not done: dynamic scanning (DAST), dependency pinning review of transitive licences, threat-model review by a human.

## API keys — 2026-11-25
* Secret handling: the token is returned once; the database holds only HMAC-SHA256(pepper, secret); scans of api_keys, audit_logs,
  users, identities, roles and memberships find no trace of the secret; list/read responses never include it.
* Authentication: strict token shape (trailing-newline bug found and fixed), constant-time compare, identical 401 for wrong secret /
  unknown prefix / malformed / truncated / expired / revoked, fail closed without the pepper, pepper rotation invalidates keys.
* Authorisation: key bound to one project (others 404), exactly its scopes (403 otherwise), no system endpoint, cannot hold
  identity or lifecycle power (5 forbidden scopes), cannot exceed its creator at issue time, cannot be widened through the member or
  role APIs, immediate revocation (also disables the service principal), revoke allowed in every project status.
* Known weakness (decision N-40): a key is not re-clamped when its creator loses permissions or leaves.
* bandit: 26 B608 baselined after review (3 new: constant column lists with bound parameters); 1 false positive annotated.
