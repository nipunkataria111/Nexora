# Validating the Anthropic integration against the REAL API

Everything below was derived from the code in this repository. Nothing here has been run against the real Anthropic API by the
assistant: **you** run it. Telemetry is deliberately deferred (section 8).

## 1. Read this first: the key is entered through the API, never through `.env`

Since the Microsoft-auth / credential change (docs/MICROSOFT_AUTH_AND_LLM_CREDENTIALS_REPORT.md) the Anthropic API key exists in
exactly one place: the database, AES-256-GCM-encrypted, written by the **LLM Configuration API**. `ANTHROPIC_API_KEY` is not a setting,
is not read by the application or by this tool, and must not be added to `.env`. The validation tool below reads the base URL and the
encrypted key from a stored configuration and decrypts it with `CREDENTIAL_ENCRYPTION_KEYS`, exactly as the worker does.

Order: (1) sign in and get an administrator token (section 6), (2) create the Anthropic configuration through the API with your key,
(3) run `nexus validate-anthropic` against that configuration (sections 3-4).

## 2. Configure `.env` (no provider key here)

```
CREDENTIAL_ENCRYPTION_KEYS=<key-id>:<base64 32 bytes>   # already generated for local use; see docs/CREDENTIAL_ENCRYPTION.md
EGRESS_ALLOWED_HOSTS=api.anthropic.com                  # default-deny egress: the API and the tool cannot reach Anthropic without it
```

* The model id is passed on the command line (`--model`); it is deliberately not hardcoded.
* The configuration's `baseUrl` is the **origin only** (`https://api.anthropic.com`). Do not add `/v1` (the SDK appends
  `/v1/messages`); the admin API and the tool both refuse it.
* The key is never printed, logged or written anywhere by the tool.

## 3. Check the configuration (no network, no cost)

```bash
cd /Users/<you>/NEXORA/backend
.venv/bin/nexus validate-anthropic --llm-config anthropic-main --model <model-id> --check-config
```

Expected: `configuration OK for model '<model-id>' at https://api.anthropic.com; no network calls were made` (exit code 0).
Otherwise one `CONFIG:` line per problem (no such configuration, provider not `anthropic`, no stored key, key unreadable with the
configured encryption keys, empty `--model`, non-https or `/v1` base URL, host not allow-listed) and exit code 2. Nothing is sent.

## 4. Run the real validation

```bash
.venv/bin/nexus validate-anthropic --llm-config anthropic-main --model <model-id> --confirm-real-calls
```

Without `--confirm-real-calls` the command refuses, sends nothing and says so. With it, about ten **small** requests are sent
(`max_tokens` 64, 256 for the tool check, 1024 for the cancelled generation). Expected cost: negligible. To run only some checks:
`--only text_and_usage streaming` (names are in the first column below).

| Check name (`--only`) | What it sends | Expected line | If it FAILS |
|---|---|---|---|
| `egress_blocks_unlisted_hosts` | nothing (a non-allow-listed host is refused locally) | `PASS egress policy` | the egress policy is not default-deny: stop and tell me |
| `model_listing` | `GET /v1/models?limit=1000` | `PASS model listing: N models in one page; your --model is listed: True` | `HTTP 4xx`: the `limit=1000` page size is not accepted by the real API; `listed: False`: that model id is not available to your key |
| `text_and_usage` | one message "Reply with the single word: pong" | `PASS ... usage input=I output=O; requests sent=1` | read the codes in the line (`llm.auth_failed` = key/permissions, `llm.not_found` = model id, `llm.rate_limited`, `llm.upstream_error`) |
| `tool_round_trip` | a message plus a tool `add_numbers`; the tool runs locally | `PASS ... tool called 1x with [(17, 25)]; answer contains 42: True; provider requests=2` | the model did not call the tool or the second request failed |
| `streaming` | the same request with `stream=true` | `PASS streaming + usage: N text chunks; usage=I/O` | streaming or usage-merging differs from the fake server |
| `invalid_key_is_mapped_and_scrubbed` | one request with a **deliberately invalid** key | `PASS 401 invalid key: mapped to ['llm.auth_failed']; provider text scrubbed: True; requests=1` | `scrubbed: False` means the real error body was not replaced by our generic text |
| `unknown_model_is_mapped` | one request with a model id that does not exist | `PASS 404/400 unknown model: mapped to ['llm.not_found']` (or `llm.bad_request`) | a different code, or none |
| `invalid_request_is_mapped` | one request with `max_tokens` = 10,000,000 | `PASS 400 invalid request: mapped to ['llm.bad_request']` | the real API accepted it, or answered with another status |
| `timeout_is_mapped_without_retry` | one request with a 50 ms total timeout | `PASS timeout: mapped to ['llm.timeout']; requests sent=1 (no retry)` | a retry happened or the code differs |
| `cancellation_stops_without_retry` | a long streamed generation, cancelled after 0.4 s | `PASS cancellation: cancelled=True; requests sent=1; failure codes=[]; stopped in <5 s` | the cancel was converted into an error, or a retry was sent |

The last four lines are always `SKIP` (`HTTP 403`, `429`, `500`, `529`): they cannot be triggered on demand against the real API, so
they are covered only by the fake-server tests. The final line is `10 passed, 0 failed, 4 not testable` and the exit code is 0
(1 if any check failed, 2 if nothing ran). **The output is safe to paste to me**: it contains verdicts, counts and our own failure
codes only, never the key or any provider text.

## 5. Which tests are mocked and which need your key

| Tests | Real API? | Key needed? |
|---|---|---|
| The automated suite (`.venv/bin/python -m pytest`) incl. all Anthropic tests | **Never**: `tests/conftest.py` blocks every non-loopback network lookup/connection and removes provider keys from the environment; `tests/unit/test_network_guard.py` proves it | No |
| `tests/integration/test_anthropic_probe.py` (the validation tool itself, against a fake server) | No | No |
| `nexus validate-anthropic --check-config` | No (configuration only; no DNS lookup either) | Needs it present, never sends it |
| `nexus validate-anthropic --confirm-real-calls` | **Yes** | **Yes** |

## 6. Entering the key through the LLM Configuration API

Prerequisites: Microsoft sign-in configured (docs/MICROSOFT_AUTHENTICATION.md) and a system administrator token (the first one is
created with `nexus admin bootstrap`; permission `llm_configuration:manage`). Running a *workflow* additionally needs the system safety
ceilings, which have no admin endpoint yet (decisions N-3 / N-52).

```bash
cd /Users/<you>/NEXORA/backend
.venv/bin/uvicorn --factory nexus.composition:create_app --host 127.0.0.1 --port 8000
```

Interactive docs: `http://localhost:8000/api/v1/docs` (Authorize with Microsoft). With `Authorization: Bearer <token>`:

| Step | Request | Expected |
|---|---|---|
| Create the configuration with the key | `POST /api/v1/admin/llm-configurations` `{"name":"anthropic-main","provider":"anthropic","baseUrl":"https://api.anthropic.com","apiKey":"<your key>"}` | `201`, an `id`, an `ETag`; body has `secretConfigured: true`, `apiKeyHint` (last 4 characters) and `apiKeyUpdatedAt`, never the key. `503 credential.encryption_unavailable` if `CREDENTIAL_ENCRYPTION_KEYS` is unset (nothing is stored) |
| Replace the key | `PATCH /api/v1/admin/llm-configurations/{id}` with header `If-Match: "<etag>"` and `{"apiKey":"<new key>"}` | `200`; the old ciphertext is overwritten in the same transaction; audit records `keyRotated: true` and the hint only |
| Connection test | `POST /api/v1/admin/llm-configurations/{id}/test` | `{"ok": true, "latencyMs": N, "statusClass": "2xx"}`; `409 llm.credential_missing` if no key is stored |
| Discover models | `POST /api/v1/admin/llm-configurations/{id}/models/refresh` | `{"discovered": N}` |
| List models | `GET /api/v1/admin/llm-configurations/{id}/models` | your model ids, capabilities empty (never guessed) |
| Record capabilities | `PATCH /api/v1/admin/llm-configurations/{id}/models/{modelId}` | `204` |
| Delete | `DELETE /api/v1/admin/llm-configurations/{id}` | `204`; the encrypted key row is deleted with it; `409` while agents/projects use it |

The fake-server end-to-end tests (`tests/api/test_anthropic_e2e.py`, `tests/api/test_anthropic_cancel_e2e.py`,
`tests/api/test_anthropic_config_api.py`) cover this exact path, including decryption at provider initialisation.

## 7. Known limitations (read before trusting a green run)

* A green Route A run validates the **provider layer**. It does **not** validate budget accounting against real prices, the run
  lifecycle, checkpoints or tool approvals with Anthropic: those are covered only by fake-server tests until Route B is unblocked.
* **Temperature is not applied** to Anthropic models: the Agent Framework's Anthropic client drops `temperature`, `top_p` and `top_k`
  for every model (decision N-44).
* **Streaming is not enabled in production.** The worker runs non-streaming because the budget middleware needs the provider's final
  usage (it never streams). Provider-level streaming is safe now (in-band stream errors are mapped to stable codes and scrubbed;
  cancel and timeout do not retry; all tested against the fake server) and `streaming` / `cancellation` above test it for real, but
  enabling it in the worker is a separate decision and is not done. Until your real run of those two checks passes, treat streaming
  as NOT production-ready.
* The egress policy buffers each response in full (bounded by `EGRESS_MAX_RESPONSE_BYTES`), so streaming is correct but not
  incremental over the network: no first-token latency benefit.
* Rate limiting (429): the client never retries (`max_retries=0`); a 429 fails the run with `llm.rate_limited` and the run can be
  resumed later. There is no back-off or `Retry-After` handling yet.
* `agent-framework-anthropic` is a beta release, pinned exactly; the real API may differ from the fake in details the fake cannot know.
* Real error bodies, rate-limit headers and any model-specific parameter rejections are exactly what this validation is meant to reveal.

## 8. Telemetry is deferred (decision N-43): what that means for you

Not implemented, on purpose: no OpenTelemetry, no Azure Application Insights, no metrics, no tracing exporter, no dashboards.
Existing structured JSON logs (with secret redaction), security audit logs and business audit events are unchanged. Consequences:
you cannot see request latency distributions, token spend over time, 429/529 rates or queue depth on a dashboard, and nothing alerts
you automatically. What you do have: the 14 verified SQL diagnostics in `docs/RUNBOOK.md`, per-run usage in the API/DB, audit rows
and the output of this validation tool.
