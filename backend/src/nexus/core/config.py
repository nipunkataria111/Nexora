"""Single centralised Settings object (env / .env only). Fails fast on invalid values."""

import json
import uuid
from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

from nexus.core.errors import ConfigurationError

GRAPH_AUDIENCES = frozenset(
    {"00000003-0000-0000-c000-000000000000", "https://graph.microsoft.com", "https://graph.microsoft.com/"}
)
# Personal Microsoft accounts (MSA) sign in under this fixed tenant id; it is never an organisation's tenant.
MSA_CONSUMER_TENANT = "9188040d-6c67-4c5b-b112-36a304b66dad"
# Authority segments that accept more than one tenant (or personal accounts): never valid for a single-tenant deployment.
MULTI_TENANT_AUTHORITY_SEGMENTS = frozenset({"common", "organizations", "consumers"})


class Settings(BaseSettings):
    # hide_input_in_errors: a validation error must never echo a value (passwords, encryption keys).
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False, hide_input_in_errors=True)

    environment: Literal["local", "test", "staging", "production"] = "local"
    app_name: str = "NEXORA"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    database_host: str
    database_port: int = Field(ge=1, le=65535)
    database_name: str
    database_user: str
    database_password: SecretStr
    # Hosted PostgreSQL (e.g. Neon). Both empty = a local server, as before. DATABASE_REMOTE_HOST names the ONE non-loopback
    # host the database guard accepts, and only while DATABASE_SSL_MODE is set.
    database_ssl_mode: Literal["", "require", "verify-ca", "verify-full"] = ""
    database_remote_host: str = ""

    auth_mode: Literal["local-dev", "entra"] = "entra"
    entra_tenant_allowlist: str = ""
    entra_audience: str = ""
    entra_issuer: str = ""  # comma-separated: v1 and v2 issuer forms
    entra_jwks_url: str = ""  # optional: skips OIDC discovery
    entra_authority: str = ""  # optional with ONE tenant (derived: login.microsoftonline.com/<tenant>/v2.0)
    entra_required_scope: str = ""  # optional hardening: scope a token must carry. Empty = C# behaviour (no scope/role check)
    entra_app_roles: str = ""  # comma-separated app roles accepted for app-only tokens; empty = no role-only tokens
    # single_tenant (default): exactly ONE tenant GUID and a tenant-specific authority. allowlisted_tenants: an explicit list of
    # tenant GUIDs (never /common, /organizations or personal accounts).
    entra_account_type: Literal["single_tenant", "allowlisted_tenants"] = "single_tenant"
    # Optional: client application ids allowed to obtain tokens for this API (checked against `azp` / `appid`). Empty = no check.
    entra_allowed_client_ids: str = ""
    entra_swagger_client_id: str = ""  # SPA public client used by Swagger "Authorize" (local/test only); no secret exists
    entra_swagger_scopes: str = ""  # comma/space separated full scope URIs, e.g. api://<api-client-id>/access_as_user
    # "Sign in with Microsoft" for MCP integrations (authentication type `entra`): a CONFIDENTIAL app registration of the tenant
    # above, with a Web redirect URI and delegated permissions to the servers' APIs. Empty client id = the type is not offered.
    # Its credential: a certificate (PEM with the private key, and the certificate's SHA-1 thumbprint) or, outside
    # staging/production only, a client secret.
    entra_integration_client_id: str = ""
    entra_integration_client_secret: SecretStr = SecretStr("")
    entra_integration_cert_path: str = ""
    entra_integration_cert_thumbprint: str = ""
    # Where Microsoft returns the browser: {API}/api/v1/integrations/oauth/entra/callback, registered on the app. And where the
    # browser is then sent: the web app's address. Both default to the local development addresses when ENVIRONMENT=local.
    integration_oauth_redirect_uri: str = ""
    frontend_base_url: str = ""
    max_request_bytes: int = Field(default=10 * 1024 * 1024, gt=0)

    # Runtime limits a NEW agent starts with, for every provider and model (the context budget is not one: it is the selected
    # model's discovered capacity). System ceilings and project settings still narrow them. Existing agents are not touched.
    agent_default_max_output_tokens: int = Field(default=16_000, gt=0)
    agent_default_max_tokens: int = Field(default=600_000, gt=0)
    agent_default_max_cost: Decimal = Field(default=Decimal(5), gt=0)
    agent_default_max_turns: int = Field(default=20, gt=0)
    agent_default_max_tool_calls: int = Field(default=20, gt=0)
    agent_default_temperature: Decimal = Field(default=Decimal("0.2"), ge=0)

    # Egress (SSRF) policy. Default deny: an empty allow-list permits no outbound host.
    egress_allowed_hosts: str = ""  # comma-separated; exact host or "*.example.com"
    egress_allow_local_http: bool = False  # loopback over http, local/test only
    egress_max_response_bytes: int = Field(default=5 * 1024 * 1024, gt=0)
    egress_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    egress_total_timeout_seconds: float = Field(default=30.0, gt=0)
    egress_max_redirects: int = Field(default=3, ge=0, le=10)
    # Exact `scheme://host[:port]` origins of self-hosted MODEL servers (e.g. Ollama) that may resolve to private/loopback
    # addresses and use http. Model egress only (never tools); no wildcards or CIDRs; metadata/link-local stay blocked.
    egress_model_private_endpoints: str = ""
    # Upper bound for a model configuration's own request timeout (slow local models, cold starts). Empty = the total timeout.
    egress_model_timeout_ceiling_seconds: float | None = Field(default=None, gt=0, le=3600)
    tool_max_output_chars: int = Field(default=20_000, gt=0)  # model-facing tool result cap

    # MCP servers (every server alike). A single request is additionally bounded by EGRESS_TOTAL_TIMEOUT_SECONDS and
    # EGRESS_MAX_RESPONSE_BYTES.
    mcp_max_tools: int = Field(default=500, gt=0)  # per connection
    mcp_max_discovery_pages: int = Field(default=20, gt=0)
    mcp_max_concurrent_calls: int = Field(default=4, gt=0)  # per connection, per worker process
    mcp_operation_timeout_seconds: float = Field(default=120.0, gt=0)  # one whole discovery or call
    mcp_max_description_chars: int = Field(default=8000, gt=0)

    # What later agents are given of earlier agents' outputs. Sizes are estimated tokens (characters / 4). Lossless reduction
    # needs nothing else; leaving parts out also needs a compaction model (configuration id + model id from the LLM catalogue,
    # normally an economical one). Unset = no extra model call, ever.
    context_compaction_enabled: bool = True
    context_compaction_min_tokens: int = Field(default=1000, gt=0)  # shorter outputs are sent exactly as written
    context_compaction_select_min_tokens: int = Field(default=0, ge=0)  # optional floor; 0: net savings alone decide
    context_compaction_min_saving_ratio: float = Field(default=0.2, gt=0, lt=1)
    # An excerpt that keeps MORE than this share of the original is not worth its omissions: the whole original is sent
    # instead (`excerpt_too_large`). 1.0 turns the guard off. Experimental default.
    context_compaction_max_retention_ratio: float = Field(default=0.70, ge=0, le=1)
    context_compaction_overhead_margin: float = Field(default=1.5, ge=1)
    context_compaction_excerpt_chars: int = Field(default=400, gt=0)
    context_compaction_reserve_ratio: float = Field(default=0.2, ge=0, lt=1)  # of the agent's context window
    context_compaction_shared_block_min_chars: int = Field(default=400, gt=0)
    context_compaction_dependency_budget_tokens: int | None = Field(default=None, gt=0)
    context_compaction_llm_configuration_id: str = ""
    context_compaction_model: str = ""
    context_compaction_context_tokens: int | None = Field(default=None, gt=0)  # default: the model's own capacity
    context_compaction_max_output_tokens: int = Field(default=1024, gt=0)
    # Retrieval of originals (`retrieve_agent_output`), offered to an agent that was handed an excerpt. Off = agents are given
    # an excerpt only when a compaction model chose it, as before. Semantic search needs an embedding model from an OpenAI-
    # compatible, Azure OpenAI or Ollama configuration; without one, search is exact + keyword.
    context_retrieval_enabled: bool = True
    context_retrieval_budget_tokens: int = Field(default=6000, gt=0)  # per agent per step, never above its free context
    context_retrieval_max_calls: int = Field(default=6, gt=0)
    context_retrieval_max_results: int = Field(default=4, ge=1, le=20)
    context_retrieval_chunk_tokens: int = Field(default=500, gt=0)
    context_retrieval_embedding_llm_configuration_id: str = ""
    context_retrieval_embedding_model: str = ""
    context_retrieval_min_similarity: float = Field(default=0.3, ge=-1, le=1)  # depends on the embedding model
    context_tool_result_dedupe_min_chars: int | None = Field(default=500, gt=0)  # None = off
    # Structured handoff, task-aware delivery and backend-managed retrieval (nexus/domain/context_settings.py).
    context_task_override: str = ""  # optional advanced: replaces the inferred task of every step (normally set per step)
    context_task_inference: bool = True  # infer each receiving agent's task automatically
    context_delivery_mode: Literal["full", "shadow", "balanced", "selective"] = "balanced"  # selective: minimum handoff, opt-in
    context_relevance_guard: Literal["semantic", "recoverable", "lexical"] = "recoverable"
    context_task_aware_compaction: bool = True  # off: every classified item of a handoff is preserved
    context_handoff_enabled: bool = True  # off: outputs are only reduced losslessly
    context_handoff_generation: Literal["auto", "deterministic", "model"] = "auto"  # model calls need a compaction model
    context_handoff_preserve_values: bool = True  # numbers, dates and identifiers of relevant sections stay in an excerpt
    context_handoff_validation: bool = True
    context_completeness_validation: bool = True
    context_compaction_strategy: Literal["adaptive", "lossless", "full"] = "adaptive"
    context_compaction_min_saving_tokens: int = Field(default=300, ge=0)
    context_backend_retrieval_enabled: bool = True  # the system fetches what the task needs; no tool call involved
    context_retrieval_strategy: Literal["hybrid", "keyword", "exact"] = "hybrid"
    context_retrieval_max_tokens_per_call: int = Field(default=2000, gt=0)
    context_retrieval_max_pages: int = Field(default=4, gt=0)
    context_retrieval_expected_ratio: float = Field(default=0.15, ge=0, le=1)  # share of omitted text fetched back
    context_full_output_fallback: bool = True
    context_overrides: str = ""  # JSON: per project / agent / workflow step (see nexus/domain/context_settings.py)

    # Worker / checkpoint operations (operational tunables, not business limits)
    worker_queue: str = "runs"
    worker_lease_seconds: float = Field(default=60.0, gt=0)
    worker_heartbeat_seconds: float = Field(default=10.0, gt=0)
    worker_poll_seconds: float = Field(default=2.0, gt=0)
    worker_job_max_attempts: int = Field(default=3, ge=1, le=10)
    worker_concurrency: int = Field(default=4, ge=1)  # runs executed at once by ONE worker process
    worker_retry_delay_seconds: float = Field(default=5.0, ge=0)  # before a handed-back job is retried (x attempt)
    api_key_pepper_secret_name: str = "api-key-pepper"  # noqa: S105 - NAME of a secret in the SecretStore
    checkpoint_hmac_secret_name: str = "checkpoint-hmac"  # noqa: S105 - NAME of the OLD signing secret (verify only)
    checkpoint_max_bytes: int = Field(default=5 * 1024 * 1024, gt=0)
    checkpoint_keep_latest: int = Field(default=20, ge=1)
    run_output_max_chars: int = Field(default=100_000, gt=0)
    # The written summary of a finished run (one model call after the run ends, on the model of the run's own agents)
    run_summary_enabled: bool = True
    run_summary_max_input_tokens: int = Field(default=12_000, gt=0)  # the facts handed to the model; also capped by its window
    run_summary_max_output_tokens: int = Field(default=900, gt=0)
    run_summary_timeout_seconds: float = Field(default=120.0, gt=0)
    run_summary_stale_seconds: float = Field(default=900.0, gt=0)  # a summary still "being written" after this is unavailable
    # per-process, per-user token buckets; 0 per-minute disables that bucket (explicit, never the default)
    rate_limit_api_per_minute: int = Field(default=600, ge=0)
    rate_limit_api_burst: int = Field(default=100, ge=1)
    rate_limit_submit_per_minute: int = Field(default=30, ge=0)
    rate_limit_submit_burst: int = Field(default=10, ge=1)
    # N-22: how long a pending tool approval / agent question may wait. UNSET (None) = never expires (the previous behaviour).
    # There is deliberately NO default period: how long a person gets is a business decision, not something to invent.
    approval_expiry_seconds: float | None = Field(default=None, gt=0)
    agent_question_expiry_seconds: float | None = Field(default=None, gt=0)
    sse_poll_seconds: float = Field(default=1.0, gt=0)
    sse_max_seconds: float = Field(default=300.0, gt=0)  # a stream always ends; clients reconnect with Last-Event-ID
    sse_max_streams: int = Field(default=200, ge=1)  # per process

    # Keyring that encrypts LLM provider credentials stored in PostgreSQL: "<key-id>:<base64 32 bytes>[,...]", first = active.
    # Required in staging/production. This is the ONLY credential-related value in the environment: provider API keys themselves
    # are entered through the LLM configuration API and stored encrypted in the database.
    credential_encryption_keys: SecretStr = SecretStr("")

    # Langfuse observability (worker traces: workflow run -> agents -> LLM generations / tools / HITL). Optional: disabled, or
    # enabled without both keys, means no tracing (a warning is logged) and NEVER a startup failure. Token usage is persisted in
    # PostgreSQL (llm_call_usage) independently of Langfuse.
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_base_url: str = "https://cloud.langfuse.com"
    langfuse_environment: str = ""  # empty = ENVIRONMENT
    langfuse_release: str = ""
    langfuse_timeout_seconds: int = Field(default=5, ge=1, le=60)  # export timeout (background thread, never the run)
    langfuse_flush_interval_seconds: float = Field(default=5.0, gt=0)
    # Prompt/response text is NOT sent by default (privacy). When enabled it is masked and truncated before export.
    langfuse_capture_content: bool = False
    langfuse_content_max_chars: int = Field(default=4000, ge=100, le=100_000)
    # Internal user UUID of the run's initiator as Langfuse user id (never e-mail or name). Off by default.
    langfuse_capture_user_id: bool = False

    # API key of the document (RAG) service, handed to approved users by GET /auth/rag-api-key so their browser can upload
    # attached documents to it. It is one app-wide key: whoever receives it can call the whole RAG API. Empty = not handed out.
    rag_api_key: SecretStr = SecretStr("")

    # Sign-in name that is approved and made system administrator on its first sign-in. Empty = nobody.
    default_admin_email: str = ""

    cors_allowed_origins: str = ""
    azure_key_vault_url: str = ""
    azure_storage_account_url: str = ""
    # Skill documents (POST /skills `documents`): "" = auto (local dir in local/test, unconfigured elsewhere), "local", "azure".
    # azure: AZURE_STORAGE_CONNECTION_STRING, else AZURE_STORAGE_ACCOUNT_URL + DefaultAzureCredential (managed identity).
    skill_document_storage: Literal["", "local", "azure"] = ""
    skill_document_local_dir: str = ".local/skill-documents"
    skill_document_container: str = ""
    azure_storage_connection_string: SecretStr = SecretStr("")

    @property
    def skill_document_backend(self) -> str:
        if self.skill_document_storage:
            return self.skill_document_storage
        return "local" if self.environment in ("local", "test") else ""

    @model_validator(mode="after")
    def _skill_document_rules(self) -> "Settings":
        if self.skill_document_storage == "local" and self.environment not in ("local", "test"):
            raise ValueError("SKILL_DOCUMENT_STORAGE=local is only allowed in local/test environments")
        return self

    @property
    def langfuse_configured(self) -> bool:
        """Tracing is active only when explicitly enabled AND both keys are present."""
        return bool(
            self.langfuse_enabled and self.langfuse_public_key.strip() and self.langfuse_secret_key.get_secret_value().strip()
        )

    @model_validator(mode="after")
    def _langfuse_rules(self) -> "Settings":
        url = self.langfuse_base_url.strip()
        if not url.startswith(("https://", "http://")):
            raise ValueError("LANGFUSE_BASE_URL must be an http(s) URL")
        if url.startswith("http://") and self.environment not in ("local", "test"):
            raise ValueError(f"LANGFUSE_BASE_URL must be https in {self.environment}")
        return self

    @field_validator("context_overrides")
    @classmethod
    def _context_overrides(cls, v: str) -> str:
        if v.strip() and not isinstance(json.loads(v), dict):  # names and values are checked where they are used
            raise ValueError("CONTEXT_OVERRIDES must be a JSON object")
        return v

    @property
    def agent_default_limits(self) -> dict[str, int | Decimal]:
        """The configured defaults, by agent field (see domain/agent_defaults)."""
        return {
            "max_output_tokens": self.agent_default_max_output_tokens,
            "max_tokens": self.agent_default_max_tokens,
            "max_cost": self.agent_default_max_cost,
            "max_turns": self.agent_default_max_turns,
            "max_tool_calls": self.agent_default_max_tool_calls,
            "temperature": self.agent_default_temperature,
        }

    @field_validator("context_compaction_llm_configuration_id", "context_retrieval_embedding_llm_configuration_id")
    @classmethod
    def _compaction_configuration_is_an_id(cls, v: str) -> str:
        return str(uuid.UUID(v.strip())) if v.strip() else ""

    @field_validator("cors_allowed_origins")
    @classmethod
    def _no_wildcard_cors(cls, v: str) -> str:
        if "*" in v:
            raise ValueError("wildcard CORS origins are not allowed")
        return v

    @model_validator(mode="after")
    def _worker_rules(self) -> "Settings":
        if self.worker_heartbeat_seconds * 2 > self.worker_lease_seconds:
            raise ValueError("WORKER_HEARTBEAT_SECONDS must be at most half of WORKER_LEASE_SECONDS")
        return self

    @model_validator(mode="after")
    def _environment_rules(self) -> "Settings":
        if self.egress_allow_local_http and self.environment not in ("local", "test"):
            raise ValueError("EGRESS_ALLOW_LOCAL_HTTP is only allowed in local/test environments")
        ceiling = self.egress_model_timeout_ceiling_seconds
        if ceiling is not None and ceiling < self.egress_total_timeout_seconds:
            raise ValueError("EGRESS_MODEL_TIMEOUT_CEILING_SECONDS must not be below EGRESS_TOTAL_TIMEOUT_SECONDS")
        if self.environment in ("staging", "production"):
            if self.auth_mode == "local-dev":
                raise ValueError("AUTH_MODE=local-dev is only allowed when ENVIRONMENT is local/test")
            for name in ("entra_tenant_allowlist", "entra_audience", "azure_key_vault_url"):
                if not getattr(self, name):
                    raise ValueError(f"{name.upper()} is required in {self.environment}")
            if not self.credential_encryption_keys.get_secret_value().strip():
                raise ValueError(f"CREDENTIAL_ENCRYPTION_KEYS is required in {self.environment}")
        return self

    @model_validator(mode="after")
    def _credential_keys(self) -> "Settings":
        raw = self.credential_encryption_keys.get_secret_value()
        if raw.strip():
            from nexus.core.keyring import parse_keyring  # local import: pure helper, no I/O

            parse_keyring(raw)  # ValueError names the problem, never the value
        return self

    @model_validator(mode="after")
    def _entra_rules(self) -> "Settings":
        """Shape checks on Entra values. Skipped for ENVIRONMENT=test, whose suites use symbolic tenant/audience names."""
        if self.environment == "test":
            return self
        for t in self.tenants:
            try:
                uuid.UUID(t)
            except ValueError:
                raise ValueError("ENTRA_TENANT_ALLOWLIST entries must be tenant GUIDs") from None
        if MSA_CONSUMER_TENANT in self.tenants:
            raise ValueError("ENTRA_TENANT_ALLOWLIST must not contain the personal-account (consumers) tenant")
        if self.entra_account_type == "single_tenant" and self.entra_configured and len(self.tenants) != 1:
            raise ValueError("ENTRA_ACCOUNT_TYPE=single_tenant requires exactly one tenant in ENTRA_TENANT_ALLOWLIST")
        if self.entra_authority:
            segments = {p.lower() for p in self.entra_authority.split("/")}
            if segments & MULTI_TENANT_AUTHORITY_SEGMENTS:
                raise ValueError("ENTRA_AUTHORITY must be tenant-specific (not /common, /organizations or /consumers)")
            if self.entra_account_type == "single_tenant" and self.tenants and not segments & self.tenants:
                raise ValueError("ENTRA_AUTHORITY must name the tenant in ENTRA_TENANT_ALLOWLIST")
        if any(a in GRAPH_AUDIENCES for a in self.audiences):
            raise ValueError("ENTRA_AUDIENCE must be this API's own app registration, never Microsoft Graph")
        secure = self.environment in ("staging", "production")
        for name in ("entra_authority", "entra_jwks_url"):
            v = getattr(self, name)
            if v and secure and not v.startswith("https://"):
                raise ValueError(f"{name.upper()} must be https in {self.environment}")
        if self.entra_configured and self.entra_authority_effective == "" and not self.entra_jwks_url:
            raise ValueError("ENTRA_AUTHORITY (or ENTRA_JWKS_URL) is required with more than one tenant")
        return self

    @model_validator(mode="after")
    def _integration_sign_in_rules(self) -> "Settings":
        """Microsoft sign-in for integrations: checked only when ENTRA_INTEGRATION_CLIENT_ID is set. Never echoes a secret."""
        if not self.entra_integration_client_id.strip():
            return self
        if self.environment != "test":
            try:
                uuid.UUID(self.entra_integration_client_id.strip())
            except ValueError:
                raise ValueError("ENTRA_INTEGRATION_CLIENT_ID must be an application (client) id GUID") from None
            if len(self.tenants) != 1:
                raise ValueError("Microsoft sign-in for integrations needs exactly one tenant in ENTRA_TENANT_ALLOWLIST")
        has_secret = bool(self.entra_integration_client_secret.get_secret_value().strip())
        has_cert = bool(self.entra_integration_cert_path.strip())
        if has_secret == has_cert:
            raise ValueError(
                "set exactly one of ENTRA_INTEGRATION_CLIENT_SECRET or ENTRA_INTEGRATION_CERT_PATH "
                "for ENTRA_INTEGRATION_CLIENT_ID"
            )
        if has_cert and not self.entra_integration_cert_thumbprint.strip():
            raise ValueError("ENTRA_INTEGRATION_CERT_THUMBPRINT is required with ENTRA_INTEGRATION_CERT_PATH")
        secure = self.environment in ("staging", "production")
        if secure and has_secret:
            raise ValueError(f"ENTRA_INTEGRATION_CLIENT_SECRET is not allowed in {self.environment}: use a certificate")
        for name in ("integration_oauth_redirect_uri", "frontend_base_url"):
            value = getattr(self, name).strip()
            if not value and self.environment not in ("local", "test"):
                raise ValueError(f"{name.upper()} is required with ENTRA_INTEGRATION_CLIENT_ID in {self.environment}")
            if value and not (value.startswith("https://") or (not secure and value.startswith("http://localhost"))):
                raise ValueError(f"{name.upper()} must be an https address (http://localhost only outside staging/production)")
        return self

    @property
    def integration_sign_in_configured(self) -> bool:
        return bool(self.entra_integration_client_id.strip())

    @property
    def integration_oauth_redirect_uri_effective(self) -> str:
        return self.integration_oauth_redirect_uri.strip() or "http://localhost:8000/api/v1/integrations/oauth/entra/callback"

    @property
    def frontend_base_url_effective(self) -> str:
        return (self.frontend_base_url.strip() or "http://localhost:5173").rstrip("/")

    @property
    def audiences(self) -> list[str]:
        return [a.strip() for a in self.entra_audience.split(",") if a.strip()]

    @property
    def allowed_client_ids(self) -> frozenset[str]:
        return frozenset(c.strip() for c in self.entra_allowed_client_ids.split(",") if c.strip())

    @property
    def app_roles(self) -> frozenset[str]:
        return frozenset(r.strip() for r in self.entra_app_roles.split(",") if r.strip())

    @property
    def swagger_scopes(self) -> list[str]:
        return self.entra_swagger_scopes.replace(",", " ").split()

    @property
    def demo_login_enabled(self) -> bool:
        """The local demo sign-in (nexus.infrastructure.auth.demo). Never outside ENVIRONMENT=local."""
        return self.environment == "local" and self.auth_mode == "local-dev"

    @property
    def entra_configured(self) -> bool:
        return bool(self.tenants and self.audiences)

    @property
    def entra_authority_effective(self) -> str:
        if self.entra_authority:
            return self.entra_authority
        ts = sorted(self.tenants)
        return f"https://login.microsoftonline.com/{ts[0]}/v2.0" if len(ts) == 1 else ""

    @property
    def issuers(self) -> list[str]:
        """Explicit ENTRA_ISSUER wins; otherwise the v2 and v1 forms are derived from each allowed tenant (as the C# does)."""
        explicit = [i.strip() for i in self.entra_issuer.split(",") if i.strip()]
        if explicit:
            return explicit
        return [
            i
            for t in sorted(self.tenants)
            for i in (f"https://login.microsoftonline.com/{t}/v2.0", f"https://sts.windows.net/{t}/")
        ]

    @property
    def tenants(self) -> set[str]:
        return {t.strip() for t in self.entra_tenant_allowlist.split(",") if t.strip()}

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]

    @property
    def approved_remote_database_host(self) -> str:
        return self.database_remote_host.strip() if self.database_ssl_mode else ""

    def database_url(self, driver: str) -> URL:
        """driver: 'postgresql+asyncpg' (runtime) or 'postgresql+psycopg' (Alembic)."""
        # The two drivers name the TLS option differently.
        tls_option = "ssl" if driver.endswith("+asyncpg") else "sslmode"
        return URL.create(
            driver,
            username=self.database_user,
            password=self.database_password.get_secret_value(),
            host=self.database_host,
            port=self.database_port,
            database=self.database_name,
            query={tls_option: self.database_ssl_mode} if self.database_ssl_mode else {},
        )


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()  # type: ignore[call-arg]
    except ValueError as exc:  # pydantic ValidationError subclasses ValueError
        # Never include input values (could contain secrets): report field names only.
        fields = sorted({".".join(map(str, e["loc"])) for e in getattr(exc, "errors", lambda: [])()})
        raise ConfigurationError(f"Invalid configuration: {', '.join(fields) or 'see environment'}") from None
