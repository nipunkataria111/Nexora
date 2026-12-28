"""Remove the model catalogue (model capabilities, metadata and pricing); keep each agent's discovered context capacity

Revision ID: 0014
Revises: 0013

* agents.model_context_tokens (new): the context capacity discovered for the agent's model. Filled from the catalogue before
  it is dropped, so existing agents resolve exactly as before. agents.context_tokens (the agent's budget) is not touched.
* agents.llm_configuration_id keeps referential integrity with its own foreign key to llm_configurations.
* llm_models is dropped. Model prices are NOT kept anywhere: run cost is no longer calculated, so cost limits are stored but
  never enforced. Downgrade recreates the table with the models agents use; prices and capabilities cannot be restored.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

_OLD_FK = "fk_agents_llm_configuration_id_llm_models"
_NEW_FK = "fk_agents_llm_configuration_id_llm_configurations"


def upgrade() -> None:
    op.add_column("agents", sa.Column("model_context_tokens", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_agents_model_context_tokens_positive"), "agents", "model_context_tokens is null or model_context_tokens > 0"
    )
    # The agent's own model, or the project default model it inherits.
    op.execute("""
        update agents a set model_context_tokens = m.context_tokens
        from llm_models m
        where m.llm_configuration_id = coalesce(a.llm_configuration_id,
                  (select default_llm_configuration_id from project_settings s where s.project_id = a.project_id))
          and m.model_id = coalesce(a.model_id,
                  (select default_model_id from project_settings s where s.project_id = a.project_id))""")
    op.drop_constraint(op.f(_OLD_FK), "agents", type_="foreignkey")
    op.create_foreign_key(op.f(_NEW_FK), "agents", "llm_configurations", ["llm_configuration_id"], ["id"])
    op.drop_table("llm_models")


def downgrade() -> None:
    op.create_table(
        "llm_models",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("llm_configuration_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("context_tokens", sa.Integer(), nullable=True),
        sa.Column("max_output_tokens", sa.Integer(), nullable=True),
        sa.Column("max_history_tokens", sa.Integer(), nullable=True),
        sa.Column("min_temperature", sa.Numeric(4, 2), nullable=True),
        sa.Column("max_temperature", sa.Numeric(4, 2), nullable=True),
        sa.Column("input_cost_per_million", sa.Numeric(12, 6), nullable=True),
        sa.Column("output_cost_per_million", sa.Numeric(12, 6), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("available", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("capabilities", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("provider_metadata", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("metadata_sources", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.CheckConstraint(
            "coalesce(context_tokens,1)>0 and coalesce(max_output_tokens,1)>0 and "
            "coalesce(input_cost_per_million,0)>=0 and coalesce(output_cost_per_million,0)>=0",
            name=op.f("ck_llm_models_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["llm_configuration_id"],
            ["llm_configurations.id"],
            name=op.f("fk_llm_models_llm_configuration_id_llm_configurations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_models")),
        sa.UniqueConstraint("llm_configuration_id", "model_id", name="uq_llm_models_config_model"),
    )
    op.execute("""
        insert into llm_models (llm_configuration_id, model_id, context_tokens)
        select llm_configuration_id, model_id, max(model_context_tokens) from agents
        where llm_configuration_id is not null and model_id is not null group by 1, 2""")
    op.drop_constraint(op.f(_NEW_FK), "agents", type_="foreignkey")
    op.create_foreign_key(
        op.f(_OLD_FK), "agents", "llm_models", ["llm_configuration_id", "model_id"], ["llm_configuration_id", "model_id"]
    )
    op.drop_constraint(op.f("ck_agents_model_context_tokens_positive"), "agents", type_="check")
    op.drop_column("agents", "model_context_tokens")
