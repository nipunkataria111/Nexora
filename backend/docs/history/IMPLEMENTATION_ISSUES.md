# Implementation Issues: C# audit findings mapped to Python corrections

Evidence: source reading only. "Re-verified" = re-checked in C# source on 2026-11-22 (grep, no execution). Full evidence in `python-migration-plan/01-csharp-assessment.md`, `04-rbac-security.md`, `05-database-schema.md`. Secret values are deliberately not reproduced.

| ID | Sev | Finding | Re-verified | Python correction | Phase |
|---|---|---|---|---|---|
| S-01 | Critical | Secrets committed in `appsettings*.json` (3 tracked files) | tracked files confirmed | Env-only config, Key Vault, gitleaks; user rotates C# secrets | 3 |
| S-02 | Critical | `GET /auth/rag-api-key` returns app-wide key to any authenticated user | yes (`AuthController.cs:24`) | Endpoint removed, then restored on 2026-11-30 so documents can be attached (risk accepted): approved users only, never project API keys, `no-store` | 8 |
| S-03 | Critical | Tool `credentialKey` = arbitrary Key Vault name sent to tool URL; no egress allow-list | not re-checked | `secret_refs` + `secret:use` + `EgressPolicy` | 5 |
| S-04/R-01/R-02 | High | `administrator` grant needs only `user.approve`; role mint+assign escalation | R-01 yes (`AdminUsersController.cs:57-58`) | `system_admin:grant`, grant-subset rule | 4 |
| S-05/R-04 | High | `artifact.read` never enforced; `tool.manage` missing from catalogue; read endpoints lack permissions | not re-checked | Full catalogue, `require()` on every route, contract tests | 4 |
| S-06 | High | HITL pending state + cancel tokens in process memory; startup interrupts all running runs | `_running` dict yes (`Workflow.cs:28,108,125`) | MAF checkpoints + `human_requests` + leased worker + reaper | 6-7 |
| S-07 | High | Global config-version hash blocks unrelated resumes | not re-checked | Per-run `config_snapshot` | 6 |
| S-08 | High | Derived tables deleted/re-inserted per config write; dual source of truth | not re-checked | Relational model sole truth | 3 |
| S-09 | High | Resume reads current workflow, not pinned | not re-checked | Immutable `workflow_versions` | 6 |
| S-10/R-05 | High | Global skills guarded by "any project" permission | not re-checked | Global `skill:*` system permissions, immutable versions | 5 |
| S-11 | Med | Untrusted text placed in trusted prompt section | not re-checked | Fixed instructions + provenance-tagged messages | 5 |
| S-12 | Med | Journal exposes raw tool I/O and exception messages | not re-checked | Redaction + `run:read_sensitive` | 6 |
| S-13 | Med | Persisted-but-ignored workflow fields | not re-checked | Reject with 422 (Q-4 Proposed) | 6 |
| S-14 | Med | Global write semaphore, `MAX(seq)+1` | file path differs from doc; not re-checked | Per-run `last_event_seq` counter | 6 |
| S-15 | Med | `EnsureCreated` + startup DDL | not re-checked | Alembic job only, advisory lock | 3 |
| S-16 | Med | `GET /models` on every agent run | not re-checked | Persisted `llm_models` | 5 |
| S-17 | Med | Resume restarts tool calls | not re-checked | `tool_invocations` idempotency, D-8 | 6 |
| S-18 | Med | Unknown provider falls back to scripted runtime | `"Scripted"` branch yes (`Workflow.cs:615`) | Fail the run; no scripted runtime in prod | 5 |
| S-19/R-12 | Med | CORS any origin; `X-Dev-User` auth; dev JWT key | CORS yes (`Program.cs:63-64,249`), header yes (`MiddlewareExtensions.cs:25`) | Config CORS allow-list; dev auth guarded | 3-4 |
| S-20 | Med | Health probes constant | not re-checked | Real probes | 4 |
| S-21 | Low | Cancel on completed run accepted | not re-checked | State machine, 409 | 6 |
| S-22..S-24 | Low | Artifacts in bytea, dead code, creator not member | not re-checked | Storage port; not migrated; creator = project_admin | 6 |
| R-09 | Med | `X-Project-Id` header fallback for project resolution | yes (`ControllerHelpers.cs:13`) | Project only from path | 4 |

## New issues found while preparing the Python work

| ID | Sev | Issue | Action |
|---|---|---|---|
| I-1 | Info | Earlier `nexus/` project missing from disk although memory said it existed | Rebuild fresh (A-1); memory updated |
| I-2 | Info | System `python3` is 3.10.0rc2 | uv-managed 3.12 (N-5) |
| I-3 | Medium | Plan DDL requires `citext` extension, absent in target DB | Avoid extension (N-2) |
| I-4 | Medium | Plan says checkpoint payload is pickle+base64 (RestrictedUnpickler); a writable table is a code-execution surface | Spike S-2 decides format; HMAC verify **before** deserialising |
| I-5 | Info | Plan's MAF API names/versions were read from wheels on 2026-11-21 and never executed | Re-verify against installed package in Phase 3 (SDK canary) |
