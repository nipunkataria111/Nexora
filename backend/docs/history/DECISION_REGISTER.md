# Decision Register

Status values: **Approved** (user confirmed in session), **Proposed** (plan default adopted provisionally; needs sign-off), **Open** (needs user input), **Blocked-by-spike**.
Source of Q/D items: `python-migration-plan/10-risks-open-questions.md`. Date of this revision: 2026-11-22.

## A. Approved in this session

| ID | Decision | Notes |
|---|---|---|
| A-1 | Build fresh in `Nexus-backend/nexus/`; earlier `nexus/` work is lost and is not recovered | Memory note about 42 tables / Alembic 0001-0002 is obsolete |
| A-2 | Only DB: `nexora` @ `localhost:5432`, user `nexora_app`. Supersedes the earlier ":54329 isolated cluster only" rule | Read-only identity check passed 2026-11-22: PG 16.14, 0 user tables, extensions: `plpgsql` only. C# DB is never read or touched |
| A-3 | Providers at go-live: OpenAI-compatible, Azure OpenAI, Anthropic (pinned beta, gated by spike S-9). Ollama and Foundry deferred | Resolves Q-1 and Q-11 |
| A-3a | 2026-11-30: **Supersedes A-3 for Ollama.** Ollama is supported through the official `agent_framework.ollama.OllamaChatClient` (`agent-framework-ollama==1.0.0b261112`, pinned) with the egress transport injected into `ollama.AsyncClient`. Keyless configurations are allowed only for providers whose registry descriptor says `auth: optional` (Ollama); keyed providers stay keyed (DB CHECK). Foundry stays deferred | One provider registry (`domain/llm_providers.py`) + MAF builders (`maf/provider_builders.py`), start-up self-check keeps them identical |
| A-3b | 2026-11-30: `EGRESS_ALLOWED_HOSTS` is **kept**. Self-hosted model endpoints are opened only through `EGRESS_MODEL_PRIVATE_ENDPOINTS` (exact origins, model egress only, never tools; metadata/link-local always blocked) | MULTI_LLM_PROVIDER_IMPLEMENTATION_PLAN.md section 10 |
| A-3c | 2026-11-30: Model limits live in `llm_models` (technical, per model; discovered or admin-set, never guessed); agents store their own runtime values (`agents.context_tokens`, `max_output_tokens`, temperature, `generation_options`) validated against them. An agent without a context budget uses the model capacity (pre-0008 behaviour); Ollama agents must set one (it becomes `num_ctx`) | Migration 0008 |
| A-4 | Q-3..Q-9, Q-12, D-1..D-9 adopt plan defaults **as Proposed** (section B) | Not approved until the user signs off |

## B. Proposed (plan defaults; do not treat as approved)

| ID | Problem | Alternatives | Recommended | Blocks |
|---|---|---|---|---|
| Q-2 | Which clients adopt MSAL PKCE, UUIDs, new enums, SSE | Byte-compatible C# contract / new contract + compat flags | New contract (03b), `legacyEnums` flag | API phase only |
| Q-3 | Must RabbitMQ per-run queues stay the real-time contract | Keep / SSE only | SSE primary, no RabbitMQ | P6-08 (SSE proceeds) |
| Q-4 | Which unimplemented step types / ignored fields are real requirements | Implement / reject | Reject with 422 `workflow.field_unsupported` | P2-04 |
| Q-5 | Skill semantics | Always-in-prompt / progressive | Progressive disclosure + explicit `preload` mode; scripts off | P5-07 |
| Q-6 | Is tenant an isolation boundary | Label / isolation | Label | schema only (additive later) |
| Q-7 | Retention / PII / encryption | unknown | **No numbers invented.** Retention columns and purge jobs built config-driven with *no default retention*; values must come from the user | P8-05 (purge), not foundation |
| Q-8 | Chat/long-term memory in scope | Yes / No | No | none |
| Q-9 | Approval policy (self-approval, approve-all) | forbid / allow | Keep approve-all; self-approval allowed, per-project flag `forbid_self_approval` | P7-02 |
| Q-12 | Cutover model | per-project / big-bang | Per-project; **ETL not executed in this task** | P10 only |
| D-1..D-2 | Historical runs, in-flight runs | see plan | Read-only ETL later; drain then interrupt | P10 only |
| D-3 | Roles with `user.approve` and `system_admin:grant` | auto-grant / manual | Manual review, no auto-grant | P10 only |
| D-4 | Bootstrap admin subject(s) | env / CLI | **Open (value needed)**: CLI `nexus admin bootstrap --subject <oid>`; needs the Entra `oid` from the user at bootstrap time. Nothing hardcoded | P4-04 execution only |
| D-5 | Skills global vs project | global library + agent copies | Global + copies (matches prompt section 11) | none |
| D-6 | Unique names per project | enforce | Enforce | none |
| D-7 | C# git history secrets | rewrite / burned | Treat as burned; user rotates (out of scope here) | none |
| D-8 | Non-idempotent tool with unknown outcome on resume | auto-retry / block+ack | Block + audited operator ack | P6-10 |
| D-9 | Reverse-ETL | yes / no | Deferred to P10 | none |

## C. Decisions arising from the additional requirements in this prompt

| ID | Problem | Alternatives | Recommended | Security / DB / API impact | Blocks |
|---|---|---|---|---|---|
| N-1 | Prompt says `nexora` on 5432; guard must verify "server identity" | Check `system_identifier` via `pg_control_system()` / compare a pinned fingerprint | Guard checks host=`localhost`/`127.0.0.1`/`::1` (explicit loopback list), port=5432, db, user, then `current_database()`, `current_user`, `inet_server_port()`. Server-identity: record `pg_control_system().system_identifier` in a gitignored `.local/db-identity` on first approved run and compare afterwards. **Needs user OK to pin** | Prevents wrong-DB migration | Migration run |
| N-2 | Extensions: schema doc uses `citext`, `pgcrypto`; DB has only `plpgsql` | Use `CREATE EXTENSION` (needs privilege) / avoid: `lower(email)` unique index + built-in `gen_random_uuid()` (PG13+) | Avoid `citext` and `pgcrypto`: `gen_random_uuid()` is core in PG16, email uniqueness via `lower(email)` partial index. No superuser needed | DB | none |
| N-3 | Ports/numbers "temperature, budgets, token limits must not be hardcoded" yet CHECK constraints need bounds | Hardcode ranges / DB-stored `system_limits` | Table `system_limits` (system safety ceilings) seeded by migration **with no invented values**: ceilings are NULL = "not configured -> run submission fails closed" until an admin sets them. Provider temperature/max-token bounds come from `llm_models` | Fail-closed config | Config-resolution phase (needs user values or admin API entry) |
| N-4 | Config hierarchy: system ceiling -> project -> agent -> run snapshot; absent-value behaviour | fallback defaults / fail | Absent value at every level => explicit `config.missing` validation error at publish/run start. No arbitrary fallbacks | API 422 | none |
| N-5 | Python 3.12 not default on machine (3.10.0rc2) | pyenv / uv-managed | `uv python install 3.12`, `.python-version` pinned | none | none |
| N-6 | Alembic driver | async env / sync psycopg | Sync `psycopg` for Alembic (simpler, advisory lock), `asyncpg` at runtime | DB | none |
| N-7 | Prompt lists table `workflow_types`, "workflow type/reference data migration" | invent codes / import from C# | Codes must come from the C# `WorkflowTypeCatalog` source (read from **source code**, not the C# DB) | Data | seed migration for workflow types |
| N-8 | Local-dev auth (`AUTH_MODE=local-dev`) vs "no hardcoded users" | header user / local JWKS fake | Local test issuer (RSA key generated at test time) used by tests; `local-dev` mode only when `ENVIRONMENT=local` + loopback bind, accepts only locally-signed tokens, creates no users | Security | none |
| N-9 | Entra tenant/app values for JWT validation | unknown | **Open (values needed from user):** `ENTRA_TENANT_ALLOWLIST`, `ENTRA_AUDIENCE`, issuer. Left empty in `.env.example`; startup fails in non-local when missing | Security | Real-token validation only (tests use fake issuer) |
| N-10 | Prompt asks for "all 105 endpoints"; matrix classifies 14 deprecated, 28 replaced | implement all literally / follow matrix | Follow matrix; produce `API_IMPLEMENTATION_MATRIX.md` mapping 105/105 to operation or documented removal | API | none |
| N-12 | Plan role `system_support` (system role granting `project:read`/`run:read` in any project) contradicts the rule `role_scope == permission_scope` | Add system-scope read permissions (e.g. `support:project_read`) / drop role | **Not seeded**; needs a decision. Recommend new system permissions `support:read_projects`, `support:read_runs`, audited, time-boxed | Security: break-glass access | none |
| N-13 | Provider returns no usage for a call: how to account | (a) charge the reservation as a conservative cap, (b) record nothing and fail closed | Implemented (b): no invented numbers; scope flagged `usage_incomplete`; further reservations on that scope raise `budget.usage_unknown`, run fails. Needs sign-off: it makes providers that never report usage unusable | Budget accuracy vs availability | none |
| N-14 | Plan lacks a permission to create/delete project secret references (`secret:use` only means attach) | Reuse `secret:use` (any attacher can mint secrets) / add `secret:manage` | **Added `secret:manage`** (project scope) via migration 0003, granted to built-in `project_admin` only. Needs sign-off | Security: separates creating secrets from using them | none |
| N-15 | REST tools: no HTTP-method column in the schema | add a column / fix the method | Fixed: REST tools POST a JSON body of the arguments. GET-style tools need a later migration | API | none |
| N-11 | Docs say ~498 person-days; prompt wants everything | one pass / phased | Phased per roadmap; each phase reports results; nothing marked Verified without executed tests | scope | none |

## D. Conflicts between documents, prompt and code

| ID | Conflict | Resolution |
|---|---|---|
| X-1 | Memory/earlier work (`nexus/`, DB `nexus_agentos_python`, :54329) vs prompt (`nexora`, :5432) | A-1, A-2 |
| X-2 | Plan docs call C# "never executed"; prompt wants baseline run (P1-03) | C# build/tests are read-only against source and need no DB; run `dotnet test` in a scratch copy only if the user allows (Open) |
| X-3 | Prompt section 10.2 forbids reading the C# connection string; C# config files are tracked in git with secrets | Never open `appsettings*.json` values. Spot-check used names only |
| X-4 | Doc says SDK pins observed 2026-11-21; versions unverified | Resolve with `uv lock` in Phase 3 and record in canary test |
| X-5 | Plan limits file size to 400 lines; project rules 500 | Use 400 |

## E. Questions still waiting on the user (non-blocking for Phase 3 foundation)

1. N-1: OK to pin the PostgreSQL `system_identifier` as the "server identity" reference on first guarded run?
2. N-3: Values for system safety ceilings (max tokens, cost, turns, tool calls, concurrency) or confirm "fail closed until an admin sets them".
3. N-7: Confirm workflow type codes may be read from the C# **source** (`WorkflowTypeCatalog`).
4. N-9 / D-4: Entra tenant id(s), API audience, and the admin `oid` to bootstrap (only needed to run real-token validation / bootstrap).
5. X-2: May I run `dotnet build/test` on a scratch copy of the C# repo for the golden corpus (no DB, no secrets)?
6. Q-7: Retention periods and PII rules (no defaults will be invented).

### N-16 (proposed) Skill trust model
Author cannot review their own version; copies keep reviewed status only for unchanged text; edits to copies need a platform
`skill:review` holder (system scope, cross-project). Needs sign-off: should a project-level reviewer role exist instead?

### N-17 (proposed) Agent step data semantics
An agent step writes its final text to EVERY key in `writes`; parallel agents' texts are joined under agent-name headings in
a fixed order. Upstream values reach later agents only as separate `<untrusted-data key="...">` user messages.
### N-18 (proposed) Router and tool step semantics
`router` reads exactly one state key whose value must equal an outgoing edge label (else default edge, else run fails
`step.unhandled`); `agentic_router` asks its agent for one label (exact case-insensitive match); tool steps pass `{read_key: value}`
as arguments (ADR-005: no free-form toolArguments); `terminal` outputs `{read_key: value}`.
### D-8 refinement (proposed) Tool-step replay
Tool steps use deterministic call ids `{run}:{step}`. A replay of an earlier SUCCESS fails the run (`tool.replay_result_unavailable`)
because outputs are not stored; a recorded FAILURE is retried on resume; `started`/`indeterminate` follow the existing rule.

### N-19 (proposed) Run budget, concurrency and output
Run budget per dimension = system ceiling, narrowed by the workflow budget, narrowed by the request; an unset dimension uses the
configured ceiling (never an invented number); a missing ceiling fails closed. `max_concurrent_runs` is enforced PER PROJECT
(project value <= system value; both must be configured). A run's final output is returned to holders of `run:read` (size-capped
by `RUN_OUTPUT_MAX_CHARS`). Each tool call is recorded as `tool.started` and `tool.completed`/`tool.failed` events, so holders
of `run:read` see which tools ran and their values: arguments are masked and bounded as for approvals; a result is size-capped
by `RUN_OUTPUT_MAX_CHARS`, with a stored secret echoed by the upstream and credential-looking keys of a JSON result masked
(a result that is not JSON is not searched for credentials). A person's answer to `ask_human` is not recorded in events.
### N-20 (proposed) Snapshot scope
The run snapshot freezes agent name, instructions, generation options and resolved config. Tools and skills are read LIVE at
execution so a disable/un-review takes effect immediately (the ToolGate re-checks every call anyway).
### N-21 (proposed) Crash accounting
When a run is finalised, reservations left by a crashed worker are charged to usage at their worst-case size (not forgotten, and
not flagged `usage_incomplete`, so a resumed run is not blocked forever).

### N-22 (proposed) Tool approvals
A tool with `requiresApproval` PAUSES the run (`awaiting_approval`); nothing (task, lease, job) is held; the request lives in the last
checkpoint and in `human_requests` (arguments redacted: credential-looking keys masked, size-bounded). Approvers need `run:approve`; the
LAST decision re-queues the run exactly once. An approval is not an authorisation: the ToolGate still re-checks the INITIATOR's live
permissions, egress, budget at call time. `approvalPolicy.mode = approve_all` can only be set by someone holding `run:approve`:
at submission, or on a waiting run with `approveAllForRun: true` in an approve decision, which also approves the other waiting
tool calls it covers; destructive tools and tools whose effect cannot be determined are never auto-approved; auto-approvals are
recorded (`decided_via = approve_all`) and audited. Rejection is reported to the model as a rejected call; the run continues.
Open: may an initiator approve their own run's request (currently yes)? Request expiry (`expired`) is not implemented.

### N-23 (proposed) — No permission cache; authorization stays live per request
Every request already pays two small indexed queries (principal, project permissions). A cache would still need a read of
`users.authz_epoch` per request to be safe, saving almost nothing, while any TTL-only cache would delay revocation (a removed
member or lost `tool:execute` would keep working). Decision: NOT built; revisit only with measurements showing the two queries
are a bottleneck. The tool gate and run submission also re-check live (see N-22). Epoch column stays for a future cache.

### N-24 (proposed) — Rate limits are per process, per user
Token buckets (`api`, `submit`) in process memory, charged after authentication. Multiple replicas multiply the effective
limit; per-IP and unauthenticated limiting belong at the gateway/WAF. A shared limiter (Redis/Postgres) needs your decision.

### N-25 (proposed) — `human_input` step instead of an agent-callable `ask_human`
A deterministic workflow step (fixed question, optional exact-match choices) built on MAF's native request_info/response_handler.
An agent deciding on its own to ask a human is deferred (spike S-5): it needs a MAF mechanism for a tool call that suspends for
free text, which is not native today.

## Projects, membership and directory (2026-11-25) — all PROPOSED, none adopted silently

### N-26 — Members are added by user id, not by e-mail
Plan row 82 allows `{userId | email}` with a uniform response for unknown e-mails. E-mail is an unverified claim (audit finding
R-03) and enumeration-safe invitation needs a pending-invitation table and a trust rule for matching an e-mail to an identity.
Built: `userId` only (unknown or not-approved users are indistinguishable: 404). NEEDED FROM YOU: should e-mail invitations
exist, and which identity claim may be trusted to match one?

### N-27 — Project lifecycle semantics
(a) `DELETE` is a SOFT delete, synchronous (204, not the planned async purge 202), refused with 409 while any run is not
terminal (cancel or wait); it frees the name and fails closed for in-flight background work (`active_project_permissions`
returns none). Hard purge / retention depends on Q-7. (b) `status` (`active|inactive|archived`) is stored and editable but does
NOT block run submission or member changes: the plan does not say what inactive/archived should forbid. NEEDED: what each status
forbids (new runs? edits? membership changes?).

### N-28 — Project tenant/domain/project-manager fields (built 2026-11-27)
`tenantId`, `domainId` and `projectManagerId` are optional on `POST` / `PATCH /projects`; reads return each id with its name.
Tenants and domains are labels (Q-6): `GET /domains`, `GET /tenants` (any approved caller) and `POST` of each
(`reference_data:manage`, audited, names unique ignoring case). Nothing is seeded; there is no rename. `DELETE /domains/{id}`
and `/tenants/{id}` (same permission, audited) are refused with 409 while any project, archived included, uses the entry;
soft-deleted projects do not block it and have it cleared. A project manager
must be an approved person (not a service account), need not be a member, and gets NO access from being named. Only a value that
changes is validated, so a project whose manager is later disabled stays editable. No migration: tables and columns are in 0001.
CONFIRM: whether a project manager must be a member, and who may maintain tenants and domains.

### N-29 — Who may create projects; creator becomes administrator
`POST /projects` needs the SYSTEM permission `project:create` (held today only by system_admin). The creator is made
`project_admin` of the new project in the same transaction (otherwise nobody could manage it: there is no admin bypass). NEEDED:
should project creation be available to every approved user, or to a dedicated role?

### N-30 — `POST /projects/{id}/validate` is not built
The C# validate checked configuration entries that no longer exist. What a project "validity" check means in the new system
(administrator present? every agent's LLM configuration usable? workflows publishable?) is undefined. NEEDED: the checks list.

### N-31 — Stricter member-change rule than the existing role endpoints
New member endpoints require the actor to hold every permission of any role they ADD OR REMOVE (unless `role:assign_privileged`),
so a member manager cannot demote a more privileged member. The existing `DELETE .../members/{u}/roles/{r}` only checks the
last-admin rule on removal. Left unchanged (instruction: do not modify working functionality); inconsistency flagged for your
decision on whether to tighten it too.

## Remaining API rows that are BLOCKED on a decision (not built, nothing assumed) — 2026-11-25

| Rows | Needed decision | ID |
|---|---|---|
| 77 dry-run | The plan says "execution plan (topological order, agents/tools resolved, budget estimate)". What is a budget ESTIMATE (worst case from ceilings? average from history?) and may a dry-run call providers (no: assumed not)? | N-32 |
| 74 workflow templates | Which templates exist, who owns their content, and are they data (DB) or code? The C# had a free-text switch; the plan only says "template code". | N-33 |
| 98 skill files | Where files live (the `skill_files` table exists but the storage backend, size cap, allowed extensions, archive handling (zip-slip/bomb) and the AV hook are undecided). | N-34 |
| 55, 56 artifacts | Same storage question (object store vs database), retention, size caps, content-type policy, signed download vs streamed. | N-35 |
| 7, 9 ad-hoc LLM probe/discover | Probing a caller-supplied URL from the server is an SSRF primitive; allowed only if the host passes the egress allow-list. Decide: require an allow-listed host, or drop in favour of the saved-configuration test/models endpoints that already exist. | N-36 |
| 104, 105 workflow-types | The type codes (open question N-7: may I read them from the C# `WorkflowTypeCatalog` source?). | N-7 |
| 67 project validate | Which checks (see N-30). | N-30 |

Built since the previous list (plan rows 95/36 are served by the immutable-versions model, see matrix notes): skill duplicate
(96), skill test (97, validation only), agent-skill detail (35), workflow stats (80).

### N-37 (proposed) — How CI gets a database
The migration guard (host/port/db/user/server identity) rejects anything but `nexora` on localhost:5432 as `nexora_app`,
by design and with no override. So the 700+ database-backed tests cannot run in a CI runner unless the runner provides a Postgres
that satisfies the guard (an identically named local database/user, which makes the guard meaningless there) or the guard learns an
explicit CI mode. Until you decide, CI runs static checks, import-linter, bandit, pip-audit and 116 DB-free tests only.

### N-38 — Two application->maf imports removed (decision applied, no behaviour change)
`agent_ids_of` and `check_answer` were pure functions living in `maf`; `application` imported them, breaking the rule that only
the worker/compiler side touches MAF. Moved to `domain` (re-exported from the old names). Architecture is now enforced by tool.

## N-29 and N-27 — DECIDED by the owner and IMPLEMENTED (2026-11-25; 735 tests pass)

### N-29 (adopted) — Only system administrators create projects
`POST /projects` requires the built-in `system_admin` ROLE (not merely the `project:create` permission: a custom role carrying
the permission gets 403 and an audited denial). The project row, the creator's membership, the `project_admin` role grant and the
audit row are ONE transaction with an explicit rollback; failure injected at the role grant and at the audit write leaves no row
behind. The creator becomes the first project admin; system admin and project admin stay distinct (a system admin who is not a
member sees nothing of another project: no bypass).

### N-27 (adopted) — Inactive and archived projects
Enforced in the SERVICE layer by one module, `application/project_guard.py` (29 guarded write paths; mutation-checked), using a
row-level SHARE lock on the project so a status change and any guarded write cannot interleave (verified by deterministic lock tests).
* inactive: read-only for the project, its members and runs. Refused (409 `project.inactive`): metadata edits, member add/update/
  remove, role assign/remove, run submission, resume, approval decisions, human answers. The worker refuses to start or resume a run
  there (run fails `project.not_active`). Allowed: all reads and history, cancelling a run, preparing content (agents, tools,
  workflows, skills, secrets), archiving.
* archived: a read-only historical record. Everything above AND every content write is refused (409 `project.archived`), DELETE is
  refused, archived projects are left out of the default `GET /projects` (`?status=archived` lists them), nothing is physically deleted.
* who: a project administrator (`project:update`) may only RESTRICT (active->inactive, active->archived, inactive->archived).
  Reactivating or restoring is `PUT /admin/projects/{id}/status`, system administrators only (403 for everyone else, incl. the
  project's own admin; it reveals and changes nothing but the status).
Refinements I chose where your decision was silent (please confirm or correct):
 (a) archiving, like deleting, is refused while any run is in progress (409 `project.has_active_runs`);
 (b) a run already EXECUTING when the status flips is allowed to finish; only starts and resumes are blocked;
 (c) cancelling a run stays allowed in every status (otherwise a paused run could never be cleaned up);
 (d) the global skill LIBRARY is not project content and is not frozen by archiving a project;
 (e) "block artifact modifications": artifacts are not built yet, so this is NOT implemented or tested; the `CONTENT` guard level is
     the hook to call from the artifact service.
Residual: `workflow_service.duplicate` has a redundant second guard (delegates to `create_workflow`); one redundant explicit rollback.

## API keys for service principals (2026-11-25) — built from the plan's 04-rbac-security.md spec; PROPOSED details below

Built: `GET/POST /projects/{id}/api-keys`, `DELETE /projects/{id}/api-keys/{key}` (all need `api_key:manage`); token `nxs_<8>_<43>`;
only HMAC-SHA256(pepper, secret) stored; token shown once with `Cache-Control: no-store`; expiry mandatory 1-365 days; revoke is
immediate and idempotent; every authentication failure is the same 401. No schema change: the table existed.

### N-39 (proposed) — A key is a real service principal, not a bearer of its creator's identity
Each key gets its own `users` row (`kind='service'`, identity issuer `nexus:api-key`), ONE membership in the key's project, and a
per-key project role (reserved name `apikey-<id>`) holding exactly the scopes. So authorisation, the tool gate's live permission
check, run ownership (`initiated_by` = the service principal), audit and the N-27 lifecycle guard all treat it as any other member,
and it can never see another project or any system endpoint. Runs started by a key are attributable to the key, not to a person.
Consequence: `GET /roles` hides the reserved roles; the role and member APIs refuse to edit, assign, remove or target them.

### N-40 (proposed) — Scopes are bounded by the creator at ISSUE time only
A key cannot be issued permissions its creator does not hold (no `role:assign_privileged` bypass for keys). It is NOT re-clamped
if the creator later loses permissions or leaves the project: the key keeps working until it expires or is revoked (pinned by a
test). Alternative if you want it: re-intersect with the creator's live permissions on every request (costs one extra query per
call and makes keys die with their creator). NEEDED: choose.

### N-41 (proposed) — Scopes a key can never hold
`api_key:manage`, `member:manage`, `role:assign`, `project:update`, `project:delete`: a leaked key must not be able to mint more keys,
add members, grant roles, edit or delete the project. System permissions are not project scopes at all. NEEDED: confirm the list.

### N-42 (operational) — The pepper
Secret `api-key-pepper` in the secret store, created once with `nexus keys init-api-pepper` (never overwrites, never prints).
Without it no key can be created and every key is rejected (fail closed). Rotating it invalidates EVERY issued key; there is no
rotation procedure yet. Not yet exercised against Azure Key Vault.

### N-43 — Telemetry backend (decision needed; nothing assumed)
Traces/metrics need an exporter and therefore a backend: Azure Monitor / Application Insights, a generic OTLP collector, or Prometheus.
Each needs a new dependency (`opentelemetry-sdk` plus an exporter), new configuration and a new secret or endpoint, and a fresh
supply-chain scan. The Agent Framework already emits spans through `opentelemetry-api`, so they will appear as soon as an SDK is
configured. Until you choose, no exporter is installed. Suggested first metrics when chosen: queue depth/age, run outcomes by failure
code, budget refusals, denied authorisations, SSE streams open, rate-limit rejections, key authentication failures.

## Anthropic (spike S-9, 2026-11-25) — decisions for you

### N-44 — Temperature is not applied to Anthropic models
MAF's `AnthropicClient` drops `temperature`, `top_p` and `top_k` unconditionally. Our agents still STORE and display a temperature, so for an
Anthropic agent that number is decorative. Options: (a) accept and document (current; a test pins it so a library change is noticed);
(b) reject temperature on agents bound to an Anthropic configuration; (c) send it ourselves for models that accept it (needs a per-model
capability list we do not have). NEEDED: choose. Until then the runbook lists it as a known gap.

### N-45 — Anthropic is enabled, but only verified against a fake
`provider = 'anthropic'` now works end to end in tests. Do not rely on it in production until it has run once against the real API with a
real (sandbox) key: model ids, error bodies, rate-limit headers and any parameter the fake does not reproduce are untested. NEEDED: a
sandbox API key (never in the repository) or your go-ahead to treat the fake as sufficient.

### N-46 — Beta dependency
`agent-framework-anthropic` is a pre-release (`1.0.0b261112`) pinned exactly; its API may change between betas. Upgrades must re-run the
S-9 tests. Also `httpx` and `httpx2` coexist in the environment (two HTTP stacks); both are pinned through the lock.

## Agent-initiated questions (spike S-5, 2026-11-25) — PROPOSED

### N-47 — How `ask_human` works and who may use it
A project admin creates a native tool (`kind=native`, `target=ask_human`, FIXED schema, `effect=compute`, `requiresApproval=true`, no
secret, no retries; any other shape is rejected) and maps it to an agent like any tool. Agent steps only: it is refused as a workflow tool
STEP. Anyone with `run:approve` in the project may answer (the existing inputs endpoint) - including the run's own initiator (same open
question as N-22). Every question costs one `tool_calls` unit of the run budget, so `maxToolCalls` bounds how often an agent can ask.
Questions never expire (N-22) and cannot be declined: the only ways out are an answer or cancelling the run.

### N-48 — The answer goes back to the model as plain tool output
The person's text is returned as `{"answer": "..."}` tool output. Unlike upstream workflow state, it is NOT wrapped as
`<untrusted-data>`: a person is a more trusted source than a tool, but a pasted answer can still carry instructions. Also, the answer is
part of the conversation stored in the signed checkpoint, so it is retained as long as checkpoints are (retention/PII: Q-7). NEEDED:
decide whether answers should be delimited like other untrusted input, and the retention rule.

### N-49 — No attachments, no decline
The original spike mentioned attachment references and a decline path; neither is built. Attachments depend on the artifact storage
decision (N-35).

## DECIDED by the owner and IMPLEMENTED (2026-11-26; 895 tests pass)

### N-47 (adopted, as stated) — agent-initiated questions
Anyone holding `run:approve` may answer, including the run's initiator; each `ask_human` call consumes one `tool_calls` budget unit; no
decline mechanism (cancel the run instead); all ToolGate checks, live permission checks and audit are unchanged. Answers are accepted ONCE and only
for the right run and request: proven for cross-run and cross-project attempts, replays, and two answers racing (barrier test; exactly one
resume job). Questions expire only if `AGENT_QUESTION_EXPIRY_SECONDS` is set (see N-22).

### N-48 (adopted, as stated) — a person's answer is untrusted data
The answer reaches the model wrapped in the same `<untrusted-data key="human_answer">` block as upstream workflow data, around the unchanged
`{"answer": "..."}` JSON. Implemented in ONE shared helper (`domain/untrusted.py`) used for both. Found and fixed while doing it:
(1) the pre-existing upstream-data wrapper did NOT neutralise a closing tag inside the data, so content could close the block early; both paths
now neutralise any `<untrusted-data` / `</untrusted-data` (any case, spacing) in the content; (2) the answer rule accepted control characters,
and a NUL byte made the database reject the write with an unhandled error (a 500): control characters other than newline/tab are now a clean 422.
System/developer instructions are never built from answer text (tested: byte-identical with benign and hostile answers). Wrapping is defence in
depth, not proof that a model ignores instructions inside data. Retention: answers live in checkpoints and follow the configured checkpoint
policy (`checkpoint_keep_latest`); no new period was introduced.

### N-49 (adopted) — attachments and decline
Attachments deferred until N-35 (artifact storage) is decided. No separate decline mechanism; run cancellation remains the alternative.

### N-22 (adopted, implemented) — approvals: self-approval allowed, configurable expiry
* Self-approval: a `run:approve` holder may approve their own run's request (tested).
* Expiry is configurable PER KIND and has NO default: `APPROVAL_EXPIRY_SECONDS` (tool approvals) and `AGENT_QUESTION_EXPIRY_SECONDS` (agent
  questions). Unset = never expires (the previous behaviour). Non-positive values are a startup error. The deadline is fixed when the request
  is created (changing the setting later does not move existing deadlines). Auto-approved calls and the workflow `human_input` step have no deadline
  (the step is not named in the decision; it can be given one later).
* An expired request is an AUTOMATIC REJECTION, not a failure: it becomes `expired` (decided_via `expiry`), the tool NEVER executes (the model is told the
  call was rejected when the run resumes), the last open request queues one resume. Enforced twice: the worker sweeper resolves overdue requests, AND
  `decide`/`provide_input` refuse a request past its deadline even before the sweeper has run (409 `request.expired`), so an expired approval cannot
  be used however the timing falls. The sweeper locks the run row first (same order as `decide`); two sweepers plus a late approval race to exactly one
  winner (tested). The N-27 lifecycle still wins: in an inactive project the request expires but the run fails `project.not_active` and nothing runs.
* Audit: `run.request_expired` (system actor) and events `approval.expired` / `input.expired`.
* NOT done / for later: per-project expiry values, warnings before expiry, notifications.

### N-50 — provider call ids are not unique (found by the concurrency tests; FIXED)
Two agents of one parallel step presented the same provider call id (OpenAI-compatible servers often emit `call_0`). The invocation ledger and the
ask_human answer link were keyed by (run, call id), so one agent received the OTHER agent's answer and the second tool call was treated as a replay
(`tool.denied.indeterminate_replay`). Both are now keyed by (agent, step, call id) (`qualify_call_id`). Not covered (pre-existing, safe direction):
the SAME agent in the SAME step repeating an id across turns is still treated as a replay of the earlier call (the tool is not re-run).

### N-51 — streaming findings for Anthropic (S-9) [the in-band-error gap below was FIXED on 2026-11-26: see the RESOLVED entry further down]
Streaming works through the egress transport (incremental text, streamed tool calls, usage merged, byte cap and status mapping apply). One gap, pinned by
a test: an in-band `error` event inside an HTTP-200 stream raises with the upstream message and records no stable failure code. The worker does not
stream, so it is unreachable today; it must be mapped before streaming is ever enabled.

## Anthropic real-API preparation (2026-11-26)

### N-51 (RESOLVED, supersedes the earlier "finding") — streaming errors are now mapped and scrubbed
HTTP-200 streams that carry an in-band `error` event, and every HTTP error body, are now reduced to a generic document in the transport
(`infrastructure/llm/scrub.py`): only a documented error TYPE survives; a stable code (`llm.rate_limited`, `llm.upstream_error`, ...) is recorded;
the provider's text never reaches an exception, a log, an event, a run row or an API response. Cancellation still propagates and is never retried
(`max_retries=0`). This also hardened the OpenAI-compatible path (same shared transport). Regression tests cover every documented error type,
hostile bodies, CRLF, model output that merely looks like an error, cancel, timeout and no-retry. **Anthropic streaming is NOT enabled in
production**: the worker never streams. The provider layer is safe for it; enabling it needs a separate decision (the budget middleware requires
the final usage) and a green real-API `streaming` + `cancellation` run by you.

### N-52 (blocker, decision needed) — the system safety ceilings have no admin API
Runs fail closed (`config.ceiling_missing`) until the single `system_limits` row is filled, and nothing in the API can fill it (it is only ever set by
tests, by SQL). So a full run through the HTTP API cannot succeed for ANY provider today, independent of Anthropic. Needs: (a) the real values
(open decision N-3: I will not invent token/cost/turn limits) and (b) a decision whether to add an admin endpoint or have an administrator set them
by SQL. Route B of `docs/ANTHROPIC_VALIDATION.md` is blocked on this and on Entra (N-9).

**Resolved (2026-12-02):** (b) an audited admin endpoint now exists: `GET /api/v1/system-limits` (any approved user) and
`PUT /api/v1/system-limits` (built-in `system_admin` role only), shown in the app as *Run Limits*. No value is built in, so a new
database still fails closed. The old `scripts/configure-runs.ps1` (which carried default numbers) was removed.

### N-53 (finding) — `AUTH_MODE=local-dev` is only a guard, there is no local login
The API always validates bearer tokens against the configured Entra key set; `local-dev` merely permits that mode in `local`/`test`. With no `ENTRA_*`
settings every authenticated call is 401. This is why real-API validation was built as `nexus validate-anthropic` (no API, no Entra, no database)
instead of "start the API and call it". A real local sign-in (or a dev-only token issuer) would be a feature needing your decision.

### N-54 (hardening, implemented) — provider-specific configuration checks
* Anthropic `baseUrl` must be the origin only: a URL ending in `/v1` is a `422` with the fix spelled out (it would have called `/v1/v1/messages`).
* Anthropic model discovery requests `limit=1000` (the real API pages 20 at a time by default; this is checked by `model_listing` in the real run).
  A response that says `has_more: true` now fails with `502 provider.incomplete_listing` instead of silently keeping a partial catalogue.
* Missing key / missing or unsupported provider configuration fail the run with `llm.secret_unavailable` / `llm.config_missing` /
  `llm.provider_unsupported` and send nothing (tested for Anthropic).

### N-55 (safety net, implemented) — the automated suite cannot reach a real provider
`tests/conftest.py` blocks every non-loopback DNS lookup and connection for the whole session and removes provider keys from the environment;
`tests/unit/test_network_guard.py` proves it (including that the Anthropic SDK's default base URL fails before any connection). The validation tool
is a CLI command, never collected by pytest, and refuses to send anything without `--confirm-real-calls`.

### N-56 — telemetry deferred (explicit, as instructed)
No OpenTelemetry, Application Insights, metrics, tracing or dashboards were added in this phase (N-43 stays open). Existing logs, security audit logs and
business audit events were not weakened. Operational limits and what remains available are in `docs/ANTHROPIC_VALIDATION.md` section 8.

### N-57 — Entra parity decisions (implemented 2026-11-26; PLEASE CONFIRM)
(1) App roles: a token without the delegated scope is accepted only if it carries a role listed in `ENTRA_APP_ROLES` (empty = none); the previous code accepted ANY role.
(2) One canonical issuer (`https://login.microsoftonline.com/<tid>/v2.0`) is stored for both v1 and v2 tokens of an allowed tenant; bootstrap with `--tenant` does the same.
(3) With Entra unset, local/test still starts (401 on every authenticated call, warning logged); staging/production refuse to start. (4) `ENTRA_ISSUER` is optional (derived).
(5) The Python API reuses the C# API app registration only if YOU choose so (audience supplied by you). (6) JIT user creation stays in `GET /api/v1/me` only; no admin bypass of project membership.
(7) ReDoc stays disabled; Swagger only in local/test. (8) Safety ceilings stay DB-only with no new endpoint (N-3/N-52): values are yours to supply.

### N-58 — a system administrator sees and operates every project (decided by the user 2026-12-09; supersedes the "no admin bypass" rule of N-12/N-57(6) for administrators)
The C# backend lets an administrator see every project, run in it and manage it without being assigned; the Python backend did not, so a new user could not be
approved (a pending user cannot be added to a project by a project administrator, and the system administrator was not a member of any project to add them to).
Now: a user holding the **built-in `system_admin` role** (approved account) passes every project-scope permission in every live project, member or not
(`require()` in `api/deps.py`, `rbac_service.active_project_permissions` for background execution), and `GET /projects` lists every live project for them.
That includes `secret:manage`, `api_key:manage` and `run:read_sensitive`: it is the full C# behaviour, chosen over a narrower "view and run only" variant.
Unchanged: nobody else gets any bypass (user_admin, custom system roles and project roles stay membership-based); a missing or deleted project is still 404; project
lifecycle gates (inactive/archived) still refuse writes; last-administrator rules still apply; every mutation is still audited with the real actor.
Onboarding endpoints: `PUT|DELETE /admin/users/{u}/projects/{p}` and `DELETE /admin/users/{u}/projects/{p}/roles/{r}` (system administrator only).

### N-59 — a rejected user can be approved later (decided by the user 2026-12-10; as in the C# backend)
Rejection is no longer terminal: `approve` is allowed from `pending` and `rejected` (`domain/auth.py`), and the system administrator's onboarding
endpoint (`PUT /admin/users/{u}/projects/{p}`) accepts a rejected user too, so the admin UI's "Approve" on a rejected user (add to project, then
approve) works. `reject` still applies to pending users only; a disabled user is still re-enabled with `enable`, not approved. The approval clears the
stored rejection reason and is audited (`user.approve`, `from: rejected`).

## Tools: any public endpoint, and the Tools page's field names (2026-11-27)

* REST tools no longer use `EGRESS_ALLOWED_HOSTS` or the 443-only rule (`EgressPolicy.for_tools()`), at save time and at call
  time. Model calls keep the allow-list. Still enforced for tools: https only, no userinfo, public addresses only (every call and
  redirect hop, IP pinned), time and size limits.
* Accepted consequence: whoever may create or edit tools decides where tool arguments are sent. To keep secrets from following,
  changing the target of a tool that has a secret now needs `secret:use`.
* The tools API also accepts and returns `shaping` and `credentialKey` (the NAME of a project secret reference, never a vault
  secret name); `kind`, `effect` and shaping ignore case; `http`/empty kind means `rest`; `PUT` is supported (`If-Match`
  optional there, so without it the last save wins); `GET` without `limit`/`cursor` returns a plain array;
  `retryBaseDelaySeconds` is returned as a number.
