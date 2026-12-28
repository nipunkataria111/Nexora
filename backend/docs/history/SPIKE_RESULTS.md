# MAF Spike Plan and Results

Status 2026-11-23: S-1 **Go**, S-2 **Go**, S-3 **Go**, S-6 **Go**, S-8 **Go**; S-5 DONE as 'approval-pause + stored answer' (2026-11-25, see below; the `InteractiveAgentExecutor` route was NOT used); S-4 partially evidenced by S-2; S-7 Not Started; S-9 READY FOR REAL-API VALIDATION (2026-11-26): everything passes against a FAKE server (incl. streaming, cancel, in-band stream errors now mapped); `nexus validate-anthropic` is built for YOU to run against the real API (docs/ANTHROPIC_VALIDATION.md). Not yet run against the real API. Location: `nexus/spikes/sNN_*/` (isolated, throw-away, no DB writes except S-2 which uses a temporary schema/table in the approved DB only after the migration guard passes, otherwise SQLite-free in-memory + file store).

Common prerequisites: Python 3.12 via uv; install exact pins from `uv lock` (`agent-framework` and sub-packages; versions to be recorded here as resolved); deterministic fake chat client with call counters; no real LLM calls and no secrets.

| Spike | Method | Pass criteria (go) | Fallback if no-go (ask user first) | Depends on | Status |
|---|---|---|---|---|---|
| S-1 Cancellation | Fake tool/LLM with counters; cancel task running `workflow.run` at (a) superstep boundary, (b) before LLM, (c) before tool; inspect `WorkflowRunState`, latest checkpoint | Counter unchanged after cancel; checkpoint restorable | Cooperative cancel flag checked in executors/middleware | SDK installed | Partial go (see Results) |
| S-2 Cross-process checkpoint | `PostgresCheckpointStorage` (HMAC verify before deserialise), `register_checkpoint_type`; run to a HITL pause in process A, restore in process B via `subprocess` | Run completes in B with identical state; tampered payload rejected | JSON-only encoding for app types | S-1 harness; DB guard | **Go** (see Results) |
| S-3 Graph stability | Compile same immutable definition N times and in separate processes; compare `workflow_name`, `graph_signature_hash` | Identical hashes; restore accepted | Pin builder ordering; derive stable ids | SDK | Not Started |
| S-4 State semantics | Prototype fan-out/fan-in with `get_state`/`set_state`; dump checkpoint contents | Documented committed-vs-pending visibility matches required C# semantics | Executor outputs instead of shared state | SDK | Not Started |
| S-5 Agent-initiated input | Declaration-only `ask_human` tool + `InteractiveAgentExecutor` via `request_info`/`@response_handler`; text, options, attachment refs; restart in the middle | Request persisted, answered after restart, agent resumes | Approval-style prompt | S-2 | DONE via approval-pause + stored answer (text/options; no attachments, no decline) |
| S-6 Middleware termination | `FunctionMiddleware`/`ChatMiddleware` raising `MiddlewareTermination` for permission and budget | Execution stops, structured error, no stack trace in output | Raise typed error mapped in executor | SDK | Not Started |
| S-7 Checkpoint growth | 50-superstep workload with `SlidingWindowStrategy`/`TruncationStrategy`; measure bytes/superstep, RSS | Bounded growth; limits recorded numerically from measurement | Prune policy + larger compaction | S-2 | Not Started |
| S-8 Dynamic skills | `DbSkillsSource` (in-memory rows first) + `FilteringSkillsSource`, `disable_load_skill_approval`, per-agent copies | Unreviewed version never reaches context (asserted on messages and tool list) | Own thin provider over `ContextProvider` | SDK | Not Started |
| S-9 Anthropic | `agent-framework-anthropic` beta against a **local fake Anthropic HTTP server** (no key): tool call, streaming, usage, error/retry, cancel | Conformance tests pass on pinned version | Defer Anthropic (user decision A-3) | SDK | DONE vs a fake; real-API validation tool ready, NOT yet run (needs your key) |

For each spike the final entry must contain: source path, run command, tests, actual output, SDK versions, limitations, recommendation, go/no-go.

## Results

Environment: Python 3.12.14, `agent-framework-core` 1.26.0 (pinned in `uv.lock`). All 27 API names used by the plan (Agent, FunctionTool, WorkflowBuilder, CheckpointStorage, SkillsProvider, register_checkpoint_type, response_handler, ...) exist in the installed package; `agent_framework.openai` and `agent_framework.anthropic` import.

### S-3 Dynamic graph stability: GO (partial scope)
Source `spikes/s01_s03/run.py` (`uv run python spikes/s01_s03/run.py`). Same definition compiled 5 times in one process gives 1 distinct `graph_signature_hash`; two separate processes give the same hash (`67c72690...`). `WorkflowBuilder(name="wf:v1")` yields checkpoints under `workflow_name="wf:v1"`.
Not yet shown: stability for graphs with fan-out/switch edges and agent executors; hash sensitivity to definition change.

### S-1 Cancellation: GO (updated after S-6)
Cancelling the asyncio task running `workflow.run` while step B is in flight raises `CancelledError`; step C never ran afterwards (counter 5 -> 5 after releasing the gate and waiting); 2 checkpoints were left; a fresh workflow restored from `get_latest()` and finished (`IDLE`, output `x|a|b|c`).
Limitations: the exception is raised rather than a `WorkflowRunState.CANCELLED` result, so our worker must set `cancelled` itself; the in-flight step is discarded and re-executed on resume (at-least-once, so `tool_invocations` idempotency is required); cancellation before LLM/tool calls via middleware is not yet shown (needs S-6 fake chat client).

### S-2 Cross-process checkpoint restore: GO
Source: `src/nexus/maf/checkpoints.py` (`PostgresCheckpointStorage`), `spikes/s02/{wf,run}.py`; regression test `tests/integration/test_s02_checkpoints.py` (`uv run python spikes/s02/run.py`). Runs against the guarded approved DB with throw-away rows deleted afterwards (verified 0 leftover rows).
Result (actual): process A runs a workflow that calls `ctx.request_info(Question, Answer)` and stops in `IDLE_WITH_PENDING_REQUESTS` with 2 checkpoints in `run_checkpoints` (pending flag true, 1194 bytes max). Separate process B loads `get_latest()`, calls `run(responses={request_id: Answer("a")}, checkpoint_id=..., checkpoint_storage=...)` and finishes `IDLE` with output `topicX|Pick for topicX|a`, so workflow state set before the restart and registered app dataclasses (`register_checkpoint_type`) survived. A flipped payload byte and a wrong HMAC key are both rejected with `checkpoint.integrity_failed` before any JSON parsing or unpickling.
Findings: (1) `decode_checkpoint_value(allowed_types=None)` disables the type restriction, so the store always passes an explicit frozenset. (2) The HMAC binds run id, checkpoint id, workflow name and payload. (3) `WorkflowContext.set_state/get_state` are synchronous in 1.26.0 (not awaitable). (4) Checkpoints are JSON with embedded pickle markers; the type allow-list is the second line of defence after the HMAC.
Limitations: HMAC key management (Key Vault, rotation) not implemented; `prune()` is written but not yet tested; agent-executor checkpoints (with `AgentSession`) not yet measured (S-7). Recommendation: adopt.

S-1 update: cancel-before-LLM (chat middleware terminates; provider calls = 0) and cancel-before-tool (function middleware terminates; tool runs = 0, loop stops) are now asserted in `tests/maf/test_s06_middleware_termination.py`. Together with the superstep-boundary result above, all three acceptance points hold. Worker still must write the `cancelled` state itself.

### S-6 Middleware termination: GO
Source `tests/fakes/chat_client.py` (deterministic scripted client composed like the real clients: FunctionInvocationLayer + ChatMiddlewareLayer + BaseChatClient, with call counters) and `tests/maf/test_s06_middleware_termination.py` (7 tests, pass).
Findings (actual behaviour, SDK 1.26.0):
1. `MiddlewareTermination` in FunctionMiddleware: tool not executed, tool loop stops (1 provider call), the `result` is substituted as the tool result. Use this for authorization denials and cancellation.
2. A plain exception in FunctionMiddleware is converted to a generic tool error ("Error: Function failed.", no internal detail leaked) but **the loop continues** and the model is called again. Never signal a security denial with a plain exception.
3. `MiddlewareTermination(result=None)` from ChatMiddleware crashes the agent (`AttributeError` on `usage_details`). Termination must carry a real `ChatResponse`; the middleware also records a failure flag (`budget.exceeded`, `run.cancelled`) that the worker uses to fail/cancel the run (the text `[stopped]` must not be treated as a normal answer).
4. After `call_next()` the chat middleware sees `context.result.usage_details`; with a provider that omits usage it is `None`, which we record as incomplete usage instead of inventing numbers.
Limitations: streaming not covered (fake client is non-streaming); budget middleware here is an in-memory test double. The DB-backed atomic reservation is still to be built and concurrency-tested. Recommendation: adopt; implement Authorizing/Budget middleware with these patterns.

### S-8 Dynamic skills: GO (with a mandatory hardening)
Source `src/nexus/maf/skills.py` (`DbSkillsSource`, `NexusSkillsProvider`, `load_agent_skill_records`), tests `tests/maf/test_s08_skills.py` (4) and `tests/integration/test_skill_loader_live.py` (3, live DB, rolled back).
Results: only reviewed + active + non-deleted skill versions are advertised or loadable; unreviewed, inactive and deleted bodies never appear in any message, instruction or tool description (asserted across all provider requests); progressive disclosure holds (body appears only after `load_skill`); `disable_load_skill_approval=True` yields no approval request; asking for an unreviewed skill by name leaks nothing. SQL loader: a new unreviewed version (edit) means an unpinned agent receives nothing, a pinned reviewed version is still served, and inactive skills are excluded.
**Finding (security):** SDK 1.26.0 registers `run_skill_script` and `read_skill_resource` and advertises them in the prompt even when no skill has scripts or resources. We replace the instruction template and filter the tool list so only `load_skill` is exposed; the test asserts the tool surface is exactly `["load_skill"]`, which doubles as the SDK canary. `allowed_tools` frontmatter is not propagated, so skills cannot grant tools.
Limitations: relies on the protected `_create_tools` hook; per-agent copy creation and the review workflow (service layer) not built; explicit `preload` mode (Q-5) not built. Recommendation: adopt with the canary.

## S-9 Anthropic through the governed path — 2026-11-25/26 — DONE against a fake server (non-streaming, streaming, cancel, timeout); NOT run against the real API

Question: can Anthropic be enabled under the same controls as the other providers (egress pinning, credential injection, usage
accounting, stable failure codes, no SDK retries)? Method: real worker + `ProviderClients` + the real MAF `AnthropicClient` +
`anthropic` SDK 2.12, with a fake Messages API at the network edge (9 end-to-end tests, 12 transport tests, 12 mutants all caught).
Findings:
1. **The Anthropic SDK 2.x uses `httpx2`, not `httpx`**, and rejects `httpx` objects (`TypeError` at construction). Our egress
   transport is an httpx transport, so it could not be plugged in. Fixed by moving the policy into one `_Forward` and adding a thin
   `EgressTransport2` for httpx2: one policy, two adapters, tested identically.
2. **MAF's Anthropic client silently drops `temperature`, `top_p`, `top_k` for EVERY model** (it logs a warning; the request has none).
   An Anthropic agent's configured temperature therefore has no effect (decision N-44).
3. `max_tokens` is sent natively; `x-api-key` + `anthropic-version` are injected by the transport; the SDK's own credential
   (`managed-by-transport`) never leaves the process; tool_use / tool_result round-trips; usage (input/output tokens) reaches the budget
   middleware; a response with no usage is flagged `usageIncomplete` and counted as 0 (never as exact); 401/429/5xx/529 map to stable
   codes after exactly one attempt; the egress allow-list applies.
4. `agent-framework-anthropic` is a BETA release (`1.0.0b261112`): now pinned exactly. `anthropic` and `httpx2` are declared as direct
   dependencies (they were only transitive).
NOT established: behaviour against the real Anthropic API (headers/limits/error bodies/new model parameters), streaming (the worker is
non-streaming), extended thinking, prompt caching, MCP/server tools, Bedrock/Vertex/Foundry variants (not enabled).

## S-5 Agent-initiated input (`ask_human`) — 2026-11-25 — DONE for text and option answers, restart-safe; attachments NOT done

Question: can an AGENT decide to ask a person something, with the run pausing (nothing held), surviving a restart, and resuming with the
answer, using native MAF mechanisms? Result: yes, WITHOUT a custom executor. Mechanism: a native tool `ask_human` with
`approval_mode="always_require"`. MAF emits its own function-approval request and the run ends `IDLE_WITH_PENDING_REQUESTS` (the same,
already-verified pause used for tool approvals). Our worker recognises the call by the tool's `kind/target` and records it as an INPUT
request (question + options from the model's arguments, `callId` stored); a person answers through the existing inputs endpoint; on
resume the worker answers MAF's approval request with "approve", MAF executes the tool through our ToolGate, and the tool's result is
the stored answer. The `InteractiveAgentExecutor` / `request_info` route from the original spike plan was NOT needed.
Established by 20 end-to-end tests (real API/worker/Postgres checkpoints, scripted model) and 20 mutants (18 caught, 2 equivalent):
pause holds nothing; a different worker process resumes; the model receives `{"answer": ...}` as the tool result; the call is governed
like any tool (mapping, live permission, budget, invocation ledger, audit); never auto-approved even under `approve_all`; cannot be
"approved" without an answer; answers are validated against the offered options; a malformed question from the (untrusted) model is
auto-rejected and the run continues; the initiator losing `tool:execute` while waiting fails the run; cancel works; the answer is
absent from events and audit details. NOT established: attachments (the original spike mentioned attachment refs), declining a
question, expiry, concurrent questions from parallel agents in one step (each is its own request, but not specifically tested).

### S-9 addendum (2026-11-26): streaming and cancellation
Streaming (5 tests): text arrives incrementally and in order; a streamed tool call arrives as the name then argument fragments and reassembles;
usage is merged (input from message_start, output from message_delta); the byte cap and status-code mapping apply to streams; credentials are the
configured ones. FINDING (pinned): an in-band `error` event in a 200 stream is not mapped to a stable code and the exception text carries the upstream
message (decision N-51); unreachable today because the worker does not stream. Cancellation (4 tests): cancelling a run while the Anthropic request
is in flight returns the worker promptly, tears the request down all the way, retries nothing, releases the budget and leaves the job succeeded; an
upstream that never answers fails the run with `llm.timeout` after one attempt; cancelling before the provider is called makes no request; a worker
cancelled mid-request hands the job back (`queued`, no failure charged) and a second worker completes the run. Still NOT established: the real API.
## S-5 addendum (2026-11-26): concurrency
Several agents of one parallel step asking at once (2 and 3 agents, every answer order): each question is its own request, the LAST answer queues ONE resume
(also when answers race), each agent receives only its own answer even when the provider's call ids collide (this found N-50), cross-run and cross-project
answers are refused, cancel keeps answered history and closes open requests, a stale resume job never advances a step with an open question.

### S-9 real-API preparation (2026-11-26)
* Streaming finding RESOLVED: in-band `error` events and HTTP error bodies are scrubbed and mapped to stable codes in the transport; no upstream text can reach
  an exception, log, event or API response (decision N-51). Regression tests: 40 pure scrub tests, 18 streaming/SDK tests, 4 worker-level tests.
* Real-API discoveries made by reading the code against how the real API behaves (each now handled and tested against the fake): the models endpoint pages 20 at a
  time (now `limit=1000`, `has_more` fails loudly); a base URL ending in `/v1` doubles the path (now refused); MAF replaces `max_tokens=0` with its default, so
  a 400 must be provoked another way (done in the validator).
* The validator (`nexus validate-anthropic`) runs 10 checks + 4 reported-as-not-testable against the real API with the production client code; it was itself
  tested against a fake server and mutation-checked: it FAILS for each way a server can be wrong (no usage, tool not called, key accepted, over-large request accepted,
  model unlisted, listing incomplete, listing rejected, stream that cannot be cancelled).
* Streaming production-readiness: provider layer ready; NOT enabled in the worker; do not enable until your real `streaming` and `cancellation` checks pass and the
  budget-middleware design for streams is decided.
* Telemetry deferred (N-43/N-56).
