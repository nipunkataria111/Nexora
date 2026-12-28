"""Multi-provider LLMs (Ollama): keyless configurations, model catalogue capabilities/availability, agent context budget

Revision ID: 0008
Revises: 0007

Additive only. No row is deleted or rewritten except two honest backfills:
* llm_models.last_seen_at := discovered_at (the moment the model was last listed is exactly that);
* llm_models.metadata_sources marks every ALREADY-SET limit/price as "admin" (before this revision nothing was ever
  discovered: every value was entered by an administrator).
agents.context_tokens stays NULL for every existing agent: NULL means "the model's context capacity", which is exactly what an
existing agent's runs resolved to before (no arbitrary limit is assigned).
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

_KEYED = "('openai_compatible','azure_openai','anthropic')"
_ADMIN_FIELDS = ("context_tokens", "max_output_tokens", "min_temperature", "max_temperature",
                 "input_cost_per_million", "output_cost_per_million")


def upgrade() -> None:
    # -- llm_configurations: a keyless configuration (Ollama without auth) has NO secret_refs row; keyed providers keep one
    op.alter_column("llm_configurations", "secret_ref_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)
    op.create_check_constraint(op.f("ck_llm_configurations_keyed_provider_secret"), "llm_configurations",
                               f"provider not in {_KEYED} or secret_ref_id is not null")
    op.add_column("llm_configurations", sa.Column("request_timeout_seconds", sa.Integer(), nullable=True))
    op.create_check_constraint(op.f("ck_llm_configurations_request_timeout"), "llm_configurations",
                               "request_timeout_seconds is null or request_timeout_seconds between 1 and 3600")

    # -- llm_models: availability, capabilities, provider metadata, where each value came from
    op.add_column("llm_models", sa.Column("available", sa.Boolean(), server_default=sa.text("true"), nullable=False))
    op.add_column("llm_models", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("llm_models", sa.Column("capabilities", postgresql.JSONB(astext_type=sa.Text()),
                                          server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column("llm_models", sa.Column("provider_metadata", postgresql.JSONB(astext_type=sa.Text()),
                                          server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column("llm_models", sa.Column("metadata_sources", postgresql.JSONB(astext_type=sa.Text()),
                                          server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.execute("update llm_models set last_seen_at = discovered_at where last_seen_at is null")
    for f in _ADMIN_FIELDS:  # field names are module constants
        op.execute(f"update llm_models set metadata_sources = metadata_sources || jsonb_build_object('{f}', 'admin') "
                   f"where {f} is not null")

    # -- agents: the agent's own context budget (NULL = the model's context capacity, the pre-0008 behaviour)
    op.add_column("agents", sa.Column("context_tokens", sa.Integer(), nullable=True))
    op.create_check_constraint(op.f("ck_agents_context_tokens_positive"), "agents",
                               "context_tokens is null or context_tokens > 0")


def downgrade() -> None:
    # A keyless configuration cannot be represented by the old schema (secret_ref_id NOT NULL): refuse rather than lose it.
    op.execute("""
        do $$ begin
          if exists (select 1 from llm_configurations where secret_ref_id is null) then
            raise exception 'downgrade refused: keyless LLM configurations exist (e.g. Ollama); delete them or add a key first';
          end if;
        end $$""")
    op.drop_constraint(op.f("ck_agents_context_tokens_positive"), "agents", type_="check")
    op.drop_column("agents", "context_tokens")
    op.drop_column("llm_models", "metadata_sources")
    op.drop_column("llm_models", "provider_metadata")
    op.drop_column("llm_models", "capabilities")
    op.drop_column("llm_models", "last_seen_at")
    op.drop_column("llm_models", "available")
    op.drop_constraint(op.f("ck_llm_configurations_request_timeout"), "llm_configurations", type_="check")
    op.drop_column("llm_configurations", "request_timeout_seconds")
    op.drop_constraint(op.f("ck_llm_configurations_keyed_provider_secret"), "llm_configurations", type_="check")
    op.alter_column("llm_configurations", "secret_ref_id", existing_type=postgresql.UUID(as_uuid=True), nullable=False)
