# LLM provider credentials: encrypted database storage and key management

Audience: administrators who configure LLM providers, and whoever operates the backend's secrets.

## 1. Rule

Provider API keys (Anthropic, OpenAI-compatible, Azure OpenAI) are entered **only** through the LLM Configuration API and stored
**only** in PostgreSQL, encrypted. They are never put in `.env`, never read from environment variables (`ANTHROPIC_API_KEY` is ignored
by design and tested), never returned by the API and never logged or audited.

The environment holds one related value: `CREDENTIAL_ENCRYPTION_KEYS`, the key that encrypts them.

## 2. API usage (permission `llm_configuration:manage`; reading needs `llm_configuration:read`)

```http
POST /api/v1/admin/llm-configurations
{"name": "anthropic-main", "provider": "anthropic", "baseUrl": "https://api.anthropic.com", "apiKey": "<key>"}

PATCH /api/v1/admin/llm-configurations/{id}          (header If-Match: "<etag>")
{"apiKey": "<new key>"}                               -> replaces the key
```

Responses (create, get, list, patch) contain `secretConfigured` (bool), `apiKeyHint` (the last 4 characters, only for keys of 20+
characters, else `null`) and `apiKeyUpdatedAt`. The key itself is write-only (`SecretStr`, max 4096 characters); a validation error
never echoes it. A frontend configuration screen should show it masked, e.g. `•••• •••• abcd` from `apiKeyHint`.

| Situation | Result |
|---|---|
| `CREDENTIAL_ENCRYPTION_KEYS` unset | `503 credential.encryption_unavailable`; nothing stored (no plaintext fallback) |
| configuration has no stored key | `409 llm.credential_missing` on test/refresh; a run fails with `llm.secret_unavailable` |
| ciphertext tampered, swapped between rows, or key not configured | `503 credential.unreadable`; a run fails with `llm.secret_unavailable` |
| delete configuration | the encrypted key row is deleted in the same transaction |

Projects and agents never hold keys: an agent references an LLM configuration; the worker decrypts that configuration's key when it
builds the provider client (`llm_service.load_api_key`, the single decryption path used by the API, the worker and the CLI).

## 3. Storage

Table `secret_refs` (migration 0005) holds each credential in exactly one place (check constraint `ck_secret_refs_one_storage`):

| Column | Content |
|---|---|
| `vault_secret_name` | pointer to Key Vault / local file store: only tool secrets created before values moved into the database |
| `ciphertext` | LLM keys and project tool secrets: `0x01 || 96-bit random nonce || AES-256-GCM(key) + 128-bit tag` |
| `encryption_key_id` | id of the keyring entry that encrypted it |
| `key_hint` | at most 4 characters (check constraint) |
| `secret_updated_at` | last time the key was set |

The GCM associated data is `nexus-credential-v1:secret_ref:<row id>`, so a ciphertext copied into another row does not decrypt.
No database extension (pgcrypto) is used: encryption happens in the application, so the database (and its backups) never sees
plaintext or the encryption key.

Project tool secrets are created with `POST /api/v1/projects/{projectId}/secret-refs` (`name`, `value`) and replaced with
`PUT /api/v1/projects/{projectId}/secret-refs/{id}` (`value`); both need `secret:manage`. Replacing the value of an older,
store-backed secret moves it into the database. A value that cannot be decrypted denies the call with
`tool.denied.secret_unavailable`. The API-key pepper (`api-key-pepper`) stays in the secret store.

**Workflow checkpoint signing** also uses this keyring: every node derives the signing key from it (HKDF-SHA256), so all API
instances and workers on one database must have the same `CREDENTIAL_ENCRYPTION_KEYS`. The entry's key id is the key version.
The older `checkpoint-hmac` secret is optional and only verifies checkpoints written before this; they are re-signed when a
node holding it resumes the run, or by `nexus keys resign-checkpoints`.

To rotate on a running deployment: add the new key SECOND on every node and restart; then move it FIRST on every node and
restart; run `nexus credentials reencrypt` (it also re-signs checkpoints); only then remove the old key.

## 4. Key management

* Format: `CREDENTIAL_ENCRYPTION_KEYS=<key-id>:<base64 32 bytes>[,<old-key-id>:<old key>...]`. The first entry encrypts; every entry
  decrypts. Invalid input stops startup with a message that never contains the value.
* Generate: `.venv/bin/python -c "from nexus.core.keyring import generate_key; print(generate_key())"`.
* Local: kept in the git-ignored `nexus/.env` (a local-only key `local-1` was generated). Staging/production: required; store it in
  Key Vault (App Service Key Vault reference) or the platform's secret settings, never in source control, never in the same backup
  set as the database.
* Rotation: put the new key **first** (`new:<key>,old:<key>`), restart API and worker, run `nexus credentials reencrypt` (re-encrypts
  every credential not under the active key; prints counts only), then remove the old entry and restart.
* Loss of the key makes the stored provider keys unrecoverable (by design): re-enter them through the API.

## 5. Verification (automated tests)

`tests/api/test_anthropic_config_api.py`, `tests/api/test_llm_configurations.py`: saved through the API, encrypted (no plaintext
bytes in the row or anywhere in `secret_refs`/`llm_configurations`/`llm_models`/audit), masked responses, replacement makes the old
ciphertext disappear, decryption at provider initialisation (the fake provider receives the stored key), wrong key / swapped row /
missing key fail closed with codes, no key in logs or 422 bodies, an `ANTHROPIC_API_KEY` in the environment is never used.
