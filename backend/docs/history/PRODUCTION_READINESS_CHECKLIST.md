# Production readiness checklist (honest status, 2026-11-25)

**Verdict: NOT production ready.** Core engine and security controls are built and tested locally; the items below marked
OPEN/UNVERIFIED block go-live. Legend: DONE = built and covered by executed tests; PARTIAL; OPEN = not built; UNVERIFIED = built
but never exercised against the real external system.

## Security
| Item | Status |
|---|---|
| No secrets in repo/DB/logs/API responses; secret store abstraction | DONE (file store local; tests prove no echo/log) |
| Azure Key Vault adapter | UNVERIFIED (never run against a real vault) |
| Entra JWT validation (issuer/audience/tenant/signature/scope, OIDC discovery, v1+v2 issuers, canonical issuer, allow-listed app roles, Graph tokens refused, fail closed in staging/production) | DONE and tested with a local key issuer (46 tests, 4 mutants caught); **UNVERIFIED against a real tenant**: you must supply tenant id/audience (docs/ENTRA_ID_CSHARP_TO_PYTHON_GAP_ANALYSIS.md section 8) |
| Swagger usable with an Entra token (bearer paste, optional auth-code + PKCE login, docs only in local/test) | DONE, not exercised against real Entra; steps in docs/RUNBOOK.md section 6 |
| Membership-first RBAC, 404 for non-members, no admin bypass, live permissions | DONE |
| Project lifecycle gate (inactive/archived read-only), system-admin-only project creation and restoration | DONE (N-27, N-29): 29 guarded writes mutation-checked; artifact writes N/A until artifacts exist |
| Denied-attempt audit (deduplicated) | DONE |
| Egress policy (https, allow-list, pinned public IP, no redirects, limits) for tools and LLM calls | DONE |
| Tool gate (7 checks), budget reservation, fail-closed ceilings | DONE |
| Rate limiting | PARTIAL: per process only (N-24); no per-IP |
| Prompt-injection posture (untrusted-data delimiting, no templated questions, redaction of approval args) | DONE (defence in depth, not a guarantee) |
| Bootstrap admin only via audited CLI | DONE |
| API keys (service principals) | DONE locally (N-39..N-42): HMAC-at-rest, shown once, expiry mandatory, revocable, project-bound, scoped, 22 mutants checked. Needs `nexus keys init-api-pepper` per environment; pepper rotation procedure and Key Vault behaviour UNVERIFIED |
| Dependency scan (pip-audit), SAST (bandit) | DONE locally on 2026-11-25: 108 packages, 0 known vulnerabilities; bandit 0 high / 0 low, 23 medium B608 all reviewed safe and baselined (`.bandit-baseline.json`, new findings fail). NOT yet automated: the CI workflow is unverified |
| Threat-model review by a human | OPEN |

## Data
| Item | Status |
|---|---|
| Alembic migrations 0001-0004, guard (host/port/db/user/server identity), round trips | DONE |
| Backups, PITR, restore drill, retention/PII policy (Q-7) | OPEN |
| Legacy data ETL / cutover | OUT OF SCOPE until approved |
| `workflow_types` seed (needs N-7 answer) | OPEN |

## Runtime
| Item | Status |
|---|---|
| Postgres job queue, leases, heartbeats, reaper, graceful drain | DONE |
| HMAC-signed checkpoints, resume, cancel, HITL approvals and questions | DONE |
| SSE events | DONE (polling; per-process cap) |
| Agent-initiated `ask_human` | DONE (S-5): concurrent questions, answers as untrusted data (N-48), prompt-injection tests. No attachments, no decline (N-49) |
| Approval / agent-question expiry | DONE (N-22): configurable per kind, no default, expired = automatic rejection that never runs the tool; 21 tests, 17 mutants (15 caught, 2 equivalent: a candidate pre-filter and a run-row lock that append_event repeats) |
| Providers: OpenAI-compatible, Azure OpenAI | DONE against fakes; UNVERIFIED against real providers |
| Anthropic | READY FOR YOUR REAL-API VALIDATION, not yet run: works against a fake server incl. streaming, cancel, timeout, 400/401/403/404/429/500/529 mapping; in-band stream errors now mapped and scrubbed (N-51); provider config validated (N-54); `nexus validate-anthropic` built and tested (10 real checks); see docs/ANTHROPIC_VALIDATION.md. Temperature is not applied (N-44); beta dependency pinned (N-46) |
| Anthropic STREAMING in production | NOT ENABLED and NOT production-ready: the worker never streams (budget middleware needs final usage). Provider layer is safe for it; needs a green real `streaming` + `cancellation` run by you and a separate decision |
| Real-API validation of runs through the HTTP API | BLOCKED ONLY ON YOUR INPUT: Entra tenant/audience values (N-9/N-53) and the system safety-ceiling values (N-3); there is still no audited admin API for the ceilings (N-52), see docs/RUNBOOK.md section 6 |
| Automated tests can never reach a real provider | DONE (N-55): non-loopback network blocked suite-wide, provider keys removed from the environment, proven by tests |
| Artifacts / file storage | OPEN (needs your storage decision) |
| MCP / native tool executors | OPEN |
| Checkpoint growth (spike S-7), load/soak, multi-replica tests | OPEN |

## API surface
14 of 105 planned rows are not built (API_IMPLEMENTATION_MATRIX.md, regenerated; 77 are implemented, 14 deliberately dropped by
the plan). Built since the first review: projects CRUD, membership, user directory, role list/assignments, skill duplicate / test,
agent-skill detail, workflow stats, and project API keys (not a planned row). Every remaining row is BLOCKED on a documented decision (DECISION_REGISTER.md "Remaining API
rows"): dry-run N-32, templates N-33, skill files N-34, artifacts N-35, ad-hoc LLM probe N-36, tenants/domains N-28,
workflow-types N-7, project validate N-30. Row 82 is built by `userId` only (N-26). Project `status` gating (inactive/archived) is ENFORCED and tested (N-27, N-29).

## Operations
| Item | Status |
|---|---|
| Structured logging with redaction | DONE |
| OpenTelemetry traces/metrics, dashboards, alerts, SLOs | DEFERRED BY DECISION (N-43/N-56), not implemented; consequences in docs/ANTHROPIC_VALIDATION.md section 8. Only the no-op `opentelemetry-api` is present; structured JSON logs with redaction and request ids exist |
| import-linter architecture contracts | DONE: 7 contracts kept; each proven by injecting a violation |
| Dockerfile + `.dockerignore`, GitHub Actions CI | WRITTEN, UNVERIFIED: the Docker daemon was not running and CI has never executed. Not claimed as done |
| docker-compose, CD, deployment manifests | OPEN |
| Runbook (`docs/RUNBOOK.md`, generated; 13 diagnostic queries executed against the schema; procedures for stuck runs, dead jobs, leaked keys, access removal, restores) | DONE for what exists. Key/pepper ROTATION procedures, backup/restore drill, on-call/escalation: OPEN |
| Health/readiness endpoints | verify before deploy (not re-audited this session) |

## Decisions still needed from you
N-3 safety-limit values (fail closed until set), N-7 workflow type codes, N-9/D-4 Entra tenant/audience/admin oid, Q-7 retention,
N-22 (self-approval, expiry), N-24 (shared rate limiter), N-26..N-51 (projects/members, remaining rows, CI database, API keys, telemetry, Anthropic, ask_human, expiry), sign-off on
N-12..N-51. Decided and implemented: N-22, N-27, N-29, N-47, N-48, N-49.
