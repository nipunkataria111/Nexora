"""remaining schema: llm, agents, tools, skills, workflows, runs, hitl, budgets, jobs, outbox, artifacts, config

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UPDATED_AT_TABLES = ("llm_configurations", "agents", "tools", "skills", "workflows", "system_limits", "project_settings")


def upgrade() -> None:
    op.create_table('outbox_events',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('aggregate_type', sa.Text(), nullable=False),
    sa.Column('aggregate_id', sa.Text(), nullable=False),
    sa.Column('event_type', sa.Text(), nullable=False),
    sa.Column('payload', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_outbox_events'))
    )
    op.create_index('ix_outbox_unpublished', 'outbox_events', ['id'], unique=False, postgresql_where=sa.text('published_at is null'))
    op.create_table('workflow_types',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('code', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), server_default=sa.text("''"), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflow_types')),
    sa.UniqueConstraint('code', name=op.f('uq_workflow_types_code')),
    sa.UniqueConstraint('name', name=op.f('uq_workflow_types_name'))
    )
    op.create_table('system_limits',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('max_output_tokens', sa.Integer(), nullable=True),
    sa.Column('max_run_tokens', sa.Integer(), nullable=True),
    sa.Column('max_run_cost', sa.Numeric(precision=20, scale=8), nullable=True),
    sa.Column('max_turns', sa.Integer(), nullable=True),
    sa.Column('max_tool_calls', sa.Integer(), nullable=True),
    sa.Column('max_concurrent_runs', sa.Integer(), nullable=True),
    sa.Column('max_temperature', sa.Numeric(precision=4, scale=2), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('coalesce(max_output_tokens,1)>0 and coalesce(max_run_tokens,1)>0 and coalesce(max_turns,1)>0 and coalesce(max_tool_calls,1)>0 and coalesce(max_concurrent_runs,1)>0 and coalesce(max_run_cost,1)>0', name=op.f('ck_system_limits_positive')),
    sa.CheckConstraint('id = 1', name=op.f('ck_system_limits_single_row')),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_system_limits_updated_by_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_system_limits'))
    )
    op.create_table('secret_refs',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=True),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('vault_secret_name', sa.Text(), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_secret_refs_created_by_users')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_secret_refs_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_secret_refs')),
    sa.UniqueConstraint('project_id', 'id', name='uq_secret_refs_project_id_id')
    )
    op.create_table('workflows',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('workflow_type_id', sa.UUID(), nullable=True),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('status', sa.String(length=16), server_default='draft', nullable=False),
    sa.Column('entry_step_key', sa.Text(), nullable=True),
    sa.Column('budget', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('input_definitions', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('draft_revision', sa.Integer(), server_default='1', nullable=False),
    sa.Column('published_version_id', sa.UUID(), nullable=True),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('legacy_id', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status in ('draft','active','paused')", name=op.f('ck_workflows_status')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_workflows_created_by_users')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_workflows_project_id_projects'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_workflows_updated_by_users')),
    sa.ForeignKeyConstraint(['workflow_type_id'], ['workflow_types.id'], name=op.f('fk_workflows_workflow_type_id_workflow_types')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflows')),
    sa.UniqueConstraint('project_id', 'id', name='uq_workflows_project_id_id')
    )
    op.create_table('llm_configurations',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('provider', sa.Text(), nullable=False),
    sa.Column('base_url', sa.Text(), nullable=True),
    sa.Column('models_path', sa.Text(), nullable=True),
    sa.Column('api_key_header', sa.Text(), nullable=True),
    sa.Column('api_key_prefix', sa.Text(), nullable=True),
    sa.Column('additional_headers', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('secret_ref_id', sa.UUID(), nullable=False),
    sa.Column('revision', sa.Integer(), server_default='1', nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('legacy_id', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("provider in ('openai_compatible','azure_openai','anthropic','ollama','foundry')", name=op.f('ck_llm_configurations_provider')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_llm_configurations_created_by_users')),
    sa.ForeignKeyConstraint(['secret_ref_id'], ['secret_refs.id'], name=op.f('fk_llm_configurations_secret_ref_id_secret_refs'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_llm_configurations_updated_by_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_configurations')),
    sa.UniqueConstraint('name', name=op.f('uq_llm_configurations_name'))
    )
    op.create_table('tools',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('target', sa.Text(), nullable=True),
    sa.Column('parameters_schema', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('effect', sa.String(length=24), nullable=False),
    sa.Column('result_shaping', sa.String(length=24), server_default='default', nullable=False),
    sa.Column('enabled', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('timeout_seconds', sa.Integer(), nullable=True),
    sa.Column('max_retries', sa.Integer(), nullable=True),
    sa.Column('retry_base_delay_seconds', sa.Numeric(precision=8, scale=3), nullable=True),
    sa.Column('is_idempotent', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('requires_approval', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('secret_ref_id', sa.UUID(), nullable=True),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('legacy_id', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("effect in ('read','compute','write_artifact','write_workspace','external','destructive')", name=op.f('ck_tools_effect')),
    sa.CheckConstraint("kind in ('native','rest','mcp')", name=op.f('ck_tools_kind')),
    sa.CheckConstraint("result_shaping in ('default','text_head_tail','artifact_file')", name=op.f('ck_tools_result_shaping')),
    sa.CheckConstraint('coalesce(timeout_seconds,1) between 1 and 3600 and coalesce(max_retries,0) between 0 and 5', name=op.f('ck_tools_limits')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_tools_created_by_users')),
    sa.ForeignKeyConstraint(['project_id', 'secret_ref_id'], ['secret_refs.project_id', 'secret_refs.id'], name=op.f('fk_tools_project_id_secret_refs')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_tools_project_id_projects'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_tools_updated_by_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tools')),
    sa.UniqueConstraint('project_id', 'id', name='uq_tools_project_id_id')
    )
    op.create_index('ix_tools_project_enabled', 'tools', ['project_id', 'enabled'], unique=False)
    op.create_table('workflow_versions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('workflow_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('definition', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('definition_sha256', sa.String(length=64), nullable=False),
    sa.Column('published_by', sa.UUID(), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['published_by'], ['users.id'], name=op.f('fk_workflow_versions_published_by_users')),
    sa.ForeignKeyConstraint(['workflow_id'], ['workflows.id'], name=op.f('fk_workflow_versions_workflow_id_workflows'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['project_id', 'workflow_id'], ['workflows.project_id', 'workflows.id'], name='fk_workflow_versions_project_workflow', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflow_versions')),
    sa.UniqueConstraint('project_id', 'id', name='uq_workflow_versions_project_id_id'),
    sa.UniqueConstraint('workflow_id', 'version', name='uq_workflow_versions_workflow_version')
    )
    op.create_table('llm_models',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('llm_configuration_id', sa.UUID(), nullable=False),
    sa.Column('model_id', sa.Text(), nullable=False),
    sa.Column('display_name', sa.Text(), nullable=True),
    sa.Column('context_tokens', sa.Integer(), nullable=True),
    sa.Column('max_output_tokens', sa.Integer(), nullable=True),
    sa.Column('max_history_tokens', sa.Integer(), nullable=True),
    sa.Column('min_temperature', sa.Numeric(precision=4, scale=2), nullable=True),
    sa.Column('max_temperature', sa.Numeric(precision=4, scale=2), nullable=True),
    sa.Column('input_cost_per_million', sa.Numeric(precision=12, scale=6), nullable=True),
    sa.Column('output_cost_per_million', sa.Numeric(precision=12, scale=6), nullable=True),
    sa.Column('enabled', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('discovered_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint('coalesce(context_tokens,1)>0 and coalesce(max_output_tokens,1)>0 and coalesce(input_cost_per_million,0)>=0 and coalesce(output_cost_per_million,0)>=0', name=op.f('ck_llm_models_positive')),
    sa.ForeignKeyConstraint(['llm_configuration_id'], ['llm_configurations.id'], name=op.f('fk_llm_models_llm_configuration_id_llm_configurations'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_models')),
    sa.UniqueConstraint('llm_configuration_id', 'model_id', name='uq_llm_models_config_model')
    )
    op.create_table('project_settings',
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('default_llm_configuration_id', sa.UUID(), nullable=True),
    sa.Column('default_model_id', sa.Text(), nullable=True),
    sa.Column('temperature', sa.Numeric(precision=4, scale=2), nullable=True),
    sa.Column('max_output_tokens', sa.Integer(), nullable=True),
    sa.Column('max_run_tokens', sa.Integer(), nullable=True),
    sa.Column('max_run_cost', sa.Numeric(precision=20, scale=8), nullable=True),
    sa.Column('max_turns', sa.Integer(), nullable=True),
    sa.Column('max_tool_calls', sa.Integer(), nullable=True),
    sa.Column('max_concurrent_runs', sa.Integer(), nullable=True),
    sa.Column('max_concurrent_agents', sa.Integer(), nullable=True),
    sa.Column('request_timeout_seconds', sa.Integer(), nullable=True),
    sa.Column('retry_policy', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('tool_limits', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('forbid_self_approval', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('coalesce(temperature,0)>=0 and coalesce(max_output_tokens,1)>0 and coalesce(max_run_tokens,1)>0 and coalesce(max_turns,1)>0 and coalesce(max_tool_calls,1)>0 and coalesce(max_concurrent_runs,1)>0 and coalesce(request_timeout_seconds,1)>0', name=op.f('ck_project_settings_positive')),
    sa.ForeignKeyConstraint(['default_llm_configuration_id'], ['llm_configurations.id'], name=op.f('fk_project_settings_default_llm_configuration_id_llm_configurations')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_project_settings_project_id_projects'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('project_id', name=op.f('pk_project_settings'))
    )
    op.create_table('runs',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('workflow_id', sa.UUID(), nullable=False),
    sa.Column('workflow_version_id', sa.UUID(), nullable=False),
    sa.Column('initiated_by', sa.UUID(), nullable=False),
    sa.Column('principal_kind', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=24), server_default='pending', nullable=False),
    sa.Column('current_step_key', sa.Text(), nullable=True),
    sa.Column('instruction', sa.Text(), nullable=False),
    sa.Column('inputs', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('budget', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('config_snapshot', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('config_snapshot_sha256', sa.String(length=64), nullable=False),
    sa.Column('approval_policy', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('idempotency_key', sa.Text(), nullable=True),
    sa.Column('failure_code', sa.Text(), nullable=True),
    sa.Column('failure_detail', sa.Text(), nullable=True),
    sa.Column('last_event_seq', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('cancel_requested_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lease_owner', sa.Text(), nullable=True),
    sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempt', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('legacy_id', sa.Text(), nullable=True),
    sa.CheckConstraint("principal_kind in ('user','api_key','service')", name=op.f('ck_runs_principal_kind')),
    sa.CheckConstraint("status in ('pending','queued','running','awaiting_approval','awaiting_input','cancelling','cancelled','completed','failed','interrupted')", name=op.f('ck_runs_status')),
    sa.ForeignKeyConstraint(['initiated_by'], ['users.id'], name=op.f('fk_runs_initiated_by_users')),
    sa.ForeignKeyConstraint(['project_id', 'workflow_id'], ['workflows.project_id', 'workflows.id'], name=op.f('fk_runs_project_id_workflows')),
    sa.ForeignKeyConstraint(['project_id', 'workflow_version_id'], ['workflow_versions.project_id', 'workflow_versions.id'], name=op.f('fk_runs_project_id_workflow_versions'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_runs_project_id_projects')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_runs')),
    sa.UniqueConstraint('project_id', 'id', name='uq_runs_project_id_id')
    )
    op.create_index('ix_runs_lease', 'runs', ['status', 'lease_expires_at'], unique=False, postgresql_where=sa.text("status in ('queued','running','cancelling')"))
    op.create_index('uq_runs_idempotency', 'runs', ['project_id', 'idempotency_key'], unique=True, postgresql_where=sa.text('idempotency_key is not null'))
    op.create_table('agents',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('instructions', sa.Text(), server_default='', nullable=False),
    sa.Column('llm_configuration_id', sa.UUID(), nullable=True),
    sa.Column('model_id', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
    sa.Column('temperature', sa.Numeric(precision=4, scale=2), nullable=True),
    sa.Column('max_output_tokens', sa.Integer(), nullable=True),
    sa.Column('max_tokens', sa.Integer(), nullable=True),
    sa.Column('max_cost', sa.Numeric(precision=20, scale=8), nullable=True),
    sa.Column('max_turns', sa.Integer(), nullable=True),
    sa.Column('max_tool_calls', sa.Integer(), nullable=True),
    sa.Column('generation_options', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('legacy_id', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status in ('active','inactive')", name=op.f('ck_agents_status')),
    sa.CheckConstraint('coalesce(temperature,0)>=0 and coalesce(max_output_tokens,1)>0 and coalesce(max_tokens,1)>0 and coalesce(max_cost,1)>0 and coalesce(max_turns,1)>0 and coalesce(max_tool_calls,1)>0', name=op.f('ck_agents_positive')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_agents_created_by_users')),
    sa.ForeignKeyConstraint(['llm_configuration_id', 'model_id'], ['llm_models.llm_configuration_id', 'llm_models.model_id'], name=op.f('fk_agents_llm_configuration_id_llm_models')),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name=op.f('fk_agents_project_id_projects'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_agents_updated_by_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_agents')),
    sa.UniqueConstraint('project_id', 'id', name='uq_agents_project_id_id')
    )
    op.create_index('ix_agents_project_status', 'agents', ['project_id', 'status'], unique=False)
    op.create_table('artifacts',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('key', sa.Text(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('content_type', sa.Text(), nullable=False),
    sa.Column('size_bytes', sa.BigInteger(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('storage_uri', sa.Text(), nullable=False),
    sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind in ('inline','file','tabular')", name=op.f('ck_artifacts_kind')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_artifacts_created_by_users')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name=op.f('fk_artifacts_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_artifacts')),
    sa.UniqueConstraint('run_id', 'key', name='uq_artifacts_run_key')
    )
    op.create_index('ix_artifacts_project_run', 'artifacts', ['project_id', 'run_id'], unique=False)
    op.create_table('background_jobs',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('queue', sa.Text(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('payload', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=True),
    sa.Column('status', sa.String(length=16), server_default='queued', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('max_attempts', sa.Integer(), nullable=False),
    sa.Column('available_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('lease_owner', sa.Text(), nullable=True),
    sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('trace_context', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status in ('queued','running','succeeded','failed','dead')", name=op.f('ck_background_jobs_status')),
    sa.CheckConstraint('max_attempts > 0', name=op.f('ck_background_jobs_max_attempts')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name=op.f('fk_background_jobs_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_background_jobs'))
    )
    op.create_index('ix_background_jobs_claim', 'background_jobs', ['queue', 'status', 'available_at'], unique=False)
    op.create_table('budget_usage',
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('scope_key', sa.Text(), nullable=False),
    sa.Column('tokens', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('cost', sa.Numeric(precision=20, scale=8), server_default='0', nullable=False),
    sa.Column('turns', sa.Integer(), server_default='0', nullable=False),
    sa.Column('tool_calls', sa.Integer(), server_default='0', nullable=False),
    sa.Column('reserved_tokens', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('reserved_cost', sa.Numeric(precision=20, scale=8), server_default='0', nullable=False),
    sa.Column('reserved_turns', sa.Integer(), server_default='0', nullable=False),
    sa.Column('reserved_tool_calls', sa.Integer(), server_default='0', nullable=False),
    sa.Column('usage_incomplete', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('tokens>=0 and cost>=0 and turns>=0 and tool_calls>=0 and reserved_tokens>=0 and reserved_cost>=0 and reserved_turns>=0 and reserved_tool_calls>=0', name=op.f('ck_budget_usage_non_negative')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name=op.f('fk_budget_usage_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('run_id', 'scope_key', name=op.f('pk_budget_usage'))
    )
    op.create_table('human_requests',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('maf_request_id', sa.Text(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='pending', nullable=False),
    sa.Column('agent_id', sa.UUID(), nullable=True),
    sa.Column('step_key', sa.Text(), nullable=True),
    sa.Column('tool_name', sa.Text(), nullable=True),
    sa.Column('arguments', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('question', sa.Text(), nullable=True),
    sa.Column('context', sa.Text(), nullable=True),
    sa.Column('options', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('max_selections', sa.Integer(), nullable=True),
    sa.Column('requested_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('decided_by', sa.UUID(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decision', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('decided_via', sa.String(length=24), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("kind in ('approval','input')", name=op.f('ck_human_requests_kind')),
    sa.CheckConstraint("status = 'pending' or decided_at is not null or status in ('cancelled','expired')", name=op.f('ck_human_requests_decided')),
    sa.CheckConstraint("status in ('pending','approved','rejected','provided','cancelled','expired')", name=op.f('ck_human_requests_status')),
    sa.ForeignKeyConstraint(['decided_by'], ['users.id'], name=op.f('fk_human_requests_decided_by_users')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name=op.f('fk_human_requests_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_human_requests')),
    sa.UniqueConstraint('run_id', 'maf_request_id', name='uq_human_requests_run_maf')
    )
    op.create_index('ix_human_requests_pending', 'human_requests', ['project_id', 'status'], unique=False, postgresql_where=sa.text("status = 'pending'"))
    op.create_table('run_agent_sessions',
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('agent_id', sa.UUID(), nullable=False),
    sa.Column('session', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name=op.f('fk_run_agent_sessions_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('run_id', 'agent_id', name=op.f('pk_run_agent_sessions'))
    )
    op.create_table('run_checkpoints',
    sa.Column('checkpoint_id', sa.Text(), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('workflow_name', sa.Text(), nullable=False),
    sa.Column('graph_signature_hash', sa.Text(), nullable=False),
    sa.Column('previous_checkpoint_id', sa.Text(), nullable=True),
    sa.Column('iteration_count', sa.Integer(), nullable=False),
    sa.Column('has_pending_requests', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('payload', sa.LargeBinary(), nullable=False),
    sa.Column('payload_hmac', sa.LargeBinary(), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name=op.f('fk_run_checkpoints_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('checkpoint_id', name=op.f('pk_run_checkpoints'))
    )
    op.create_table('run_events',
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('seq', sa.BigInteger(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('type', sa.Text(), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('step_key', sa.Text(), nullable=True),
    sa.Column('agent_id', sa.UUID(), nullable=True),
    sa.Column('data', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('sensitive', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.CheckConstraint('seq > 0', name=op.f('ck_run_events_seq')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name=op.f('fk_run_events_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('run_id', 'seq', name=op.f('pk_run_events'))
    )
    op.create_index('ix_run_events_project_time', 'run_events', ['project_id', 'occurred_at'], unique=False)
    op.create_table('run_steps',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('step_key', sa.Text(), nullable=False),
    sa.Column('attempt', sa.Integer(), server_default='1', nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('input_tokens', sa.Integer(), nullable=True),
    sa.Column('output_tokens', sa.Integer(), nullable=True),
    sa.Column('cost', sa.Numeric(precision=20, scale=8), nullable=True),
    sa.Column('error_code', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name=op.f('fk_run_steps_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_run_steps')),
    sa.UniqueConstraint('run_id', 'step_key', 'attempt', name='uq_run_steps_run_key_attempt')
    )
    op.create_table('tool_invocations',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('tool_id', sa.UUID(), nullable=True),
    sa.Column('tool_name', sa.Text(), nullable=False),
    sa.Column('step_key', sa.Text(), nullable=True),
    sa.Column('agent_id', sa.UUID(), nullable=True),
    sa.Column('call_id', sa.Text(), nullable=False),
    sa.Column('idempotency_key', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_code', sa.Text(), nullable=True),
    sa.Column('input_sha256', sa.String(length=64), nullable=True),
    sa.Column('output_size', sa.Integer(), nullable=True),
    sa.Column('truncated', sa.Boolean(), server_default='false', nullable=False),
    sa.CheckConstraint("status in ('started','succeeded','failed','indeterminate')", name=op.f('ck_tool_invocations_status')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name=op.f('fk_tool_invocations_run_id_runs'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tool_id'], ['tools.id'], name=op.f('fk_tool_invocations_tool_id_tools'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tool_invocations')),
    sa.UniqueConstraint('run_id', 'call_id', name='uq_tool_invocations_run_call')
    )
    op.create_table('agent_tools',
    sa.Column('agent_id', sa.UUID(), nullable=False),
    sa.Column('tool_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['project_id', 'agent_id'], ['agents.project_id', 'agents.id'], name=op.f('fk_agent_tools_project_id_agents'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['project_id', 'tool_id'], ['tools.project_id', 'tools.id'], name=op.f('fk_agent_tools_project_id_tools'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('agent_id', 'tool_id', name=op.f('pk_agent_tools'))
    )
    op.create_table('skills',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('scope', sa.String(length=16), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=True),
    sa.Column('owner_agent_id', sa.UUID(), nullable=True),
    sa.Column('source_skill_id', sa.UUID(), nullable=True),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('category', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=16), server_default='draft', nullable=False),
    sa.Column('current_version_id', sa.UUID(), nullable=True),
    sa.Column('has_code', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('row_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('legacy_id', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(scope='library' and project_id is null and owner_agent_id is null) or (scope='agent_copy' and project_id is not null and owner_agent_id is not null and source_skill_id is not null)", name=op.f('ck_skills_scope_shape')),
    sa.CheckConstraint("status in ('draft','active','inactive')", name=op.f('ck_skills_status')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_skills_created_by_users')),
    sa.ForeignKeyConstraint(['project_id', 'owner_agent_id'], ['agents.project_id', 'agents.id'], name=op.f('fk_skills_project_id_agents'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_skill_id'], ['skills.id'], name=op.f('fk_skills_source_skill_id_skills')),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_skills_updated_by_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_skills'))
    )
    op.create_index('ix_skills_owner', 'skills', ['owner_agent_id'], unique=False)
    op.create_table('workflow_steps',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('workflow_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('step_key', sa.Text(), nullable=False),
    sa.Column('type', sa.String(length=16), nullable=False),
    sa.Column('agent_id', sa.UUID(), nullable=True),
    sa.Column('tool_id', sa.UUID(), nullable=True),
    sa.Column('reads', sa.dialects.postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
    sa.Column('writes', sa.dialects.postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
    sa.Column('position', sa.Integer(), server_default='0', nullable=False),
    sa.CheckConstraint("type <> 'tool' or tool_id is not null", name=op.f('ck_workflow_steps_tool_requires_tool')),
    sa.CheckConstraint("type in ('tool','agent','router','agentic_router','terminal')", name=op.f('ck_workflow_steps_type')),
    sa.CheckConstraint("type not in ('agent','agentic_router') or agent_id is not null", name=op.f('ck_workflow_steps_agent_requires_agent')),
    sa.ForeignKeyConstraint(['project_id', 'agent_id'], ['agents.project_id', 'agents.id'], name=op.f('fk_workflow_steps_project_id_agents')),
    sa.ForeignKeyConstraint(['project_id', 'tool_id'], ['tools.project_id', 'tools.id'], name=op.f('fk_workflow_steps_project_id_tools'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['project_id', 'workflow_id'], ['workflows.project_id', 'workflows.id'], name=op.f('fk_workflow_steps_project_id_workflows'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflow_steps')),
    sa.UniqueConstraint('workflow_id', 'id', name='uq_workflow_steps_workflow_id_id'),
    sa.UniqueConstraint('workflow_id', 'step_key', name='uq_workflow_steps_workflow_key')
    )
    op.create_index('ix_workflow_steps_workflow_position', 'workflow_steps', ['workflow_id', 'position'], unique=False)
    op.create_table('skill_versions',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('skill_id', sa.UUID(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('body_sha256', sa.String(length=64), nullable=False),
    sa.Column('frontmatter', sa.dialects.postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('reviewed', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('reviewed_by', sa.UUID(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('provenance', sa.Text(), nullable=True),
    sa.Column('conflicts', sa.dialects.postgresql.ARRAY(sa.UUID()), server_default=sa.text("'{}'"), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('not reviewed or (reviewed_by is not null and reviewed_at is not null)', name=op.f('ck_skill_versions_review_complete')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_skill_versions_created_by_users')),
    sa.ForeignKeyConstraint(['reviewed_by'], ['users.id'], name=op.f('fk_skill_versions_reviewed_by_users')),
    sa.ForeignKeyConstraint(['skill_id'], ['skills.id'], name=op.f('fk_skill_versions_skill_id_skills'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_skill_versions')),
    sa.UniqueConstraint('skill_id', 'version', name='uq_skill_versions_skill_version')
    )
    op.create_table('workflow_edges',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('workflow_id', sa.UUID(), nullable=False),
    sa.Column('from_step_id', sa.UUID(), nullable=False),
    sa.Column('to_step_id', sa.UUID(), nullable=False),
    sa.Column('label', sa.Text(), nullable=True),
    sa.Column('is_default', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('position', sa.Integer(), server_default='0', nullable=False),
    sa.CheckConstraint('from_step_id <> to_step_id', name=op.f('ck_workflow_edges_no_self_loop')),
    sa.ForeignKeyConstraint(['workflow_id', 'from_step_id'], ['workflow_steps.workflow_id', 'workflow_steps.id'], name=op.f('fk_workflow_edges_from_step'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['workflow_id', 'to_step_id'], ['workflow_steps.workflow_id', 'workflow_steps.id'], name=op.f('fk_workflow_edges_to_step'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflow_edges'))
    )
    op.create_index('uq_workflow_edges_default', 'workflow_edges', ['from_step_id'], unique=True, postgresql_where=sa.text('is_default'))
    op.create_table('workflow_step_agents',
    sa.Column('step_id', sa.UUID(), nullable=False),
    sa.Column('agent_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('position', sa.Integer(), server_default='0', nullable=False),
    sa.ForeignKeyConstraint(['project_id', 'agent_id'], ['agents.project_id', 'agents.id'], name=op.f('fk_workflow_step_agents_project_id_agents')),
    sa.ForeignKeyConstraint(['step_id'], ['workflow_steps.id'], name=op.f('fk_workflow_step_agents_step_id_workflow_steps'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('step_id', 'agent_id', name=op.f('pk_workflow_step_agents'))
    )
    op.create_table('agent_skills',
    sa.Column('agent_id', sa.UUID(), nullable=False),
    sa.Column('skill_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('position', sa.Integer(), server_default='0', nullable=False),
    sa.Column('pinned_version_id', sa.UUID(), nullable=True),
    sa.Column('preload', sa.Boolean(), server_default='false', nullable=False),
    sa.ForeignKeyConstraint(['pinned_version_id'], ['skill_versions.id'], name=op.f('fk_agent_skills_pinned_version_id_skill_versions')),
    sa.ForeignKeyConstraint(['project_id', 'agent_id'], ['agents.project_id', 'agents.id'], name=op.f('fk_agent_skills_project_id_agents'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['skill_id'], ['skills.id'], name=op.f('fk_agent_skills_skill_id_skills'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('agent_id', 'skill_id', name=op.f('pk_agent_skills'))
    )
    op.create_table('skill_files',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('skill_id', sa.UUID(), nullable=False),
    sa.Column('version_id', sa.UUID(), nullable=False),
    sa.Column('file_name', sa.Text(), nullable=False),
    sa.Column('content_type', sa.Text(), nullable=False),
    sa.Column('size_bytes', sa.BigInteger(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('storage_uri', sa.Text(), nullable=False),
    sa.CheckConstraint('size_bytes >= 0', name=op.f('ck_skill_files_size')),
    sa.ForeignKeyConstraint(['skill_id'], ['skills.id'], name=op.f('fk_skill_files_skill_id_skills'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['version_id'], ['skill_versions.id'], name=op.f('fk_skill_files_version_id_skill_versions'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_skill_files')),
    sa.UniqueConstraint('version_id', 'file_name', name='uq_skill_files_version_name')
    )

    # Circular references created after both tables exist (deferrable).
    op.create_foreign_key("fk_workflows_published_version", "workflows", "workflow_versions", ["published_version_id"], ["id"],
                          deferrable=True, initially="DEFERRED")
    op.create_foreign_key("fk_skills_current_version", "skills", "skill_versions", ["current_version_id"], ["id"],
                          deferrable=True, initially="DEFERRED")

    op.execute("create index ix_runs_project_created on runs (project_id, created_at desc)")
    op.execute("create index ix_run_checkpoints_run_created on run_checkpoints (run_id, created_at desc)")
    op.execute("create index ix_run_checkpoints_workflow on run_checkpoints (workflow_name, created_at desc)")

    # Expression-based unique indexes (not reflected by autogenerate).
    op.execute("create unique index uq_secret_refs_scope_name on secret_refs "
               "(coalesce(project_id, '00000000-0000-0000-0000-000000000000'::uuid), name)")
    op.execute("create unique index uq_agents_name_lower on agents (project_id, lower(name)) where deleted_at is null")
    op.execute("create unique index uq_tools_name_lower on tools (project_id, lower(name)) where deleted_at is null")
    op.execute("create unique index uq_skills_library_name on skills (lower(name)) "
               "where scope = 'library' and deleted_at is null")
    op.execute("create unique index uq_workflows_name_lower on workflows (project_id, lower(name)) where deleted_at is null")
    op.execute("create unique index uq_workflow_edges_label on workflow_edges (workflow_id, from_step_id, coalesce(label, ''))")

    for t in UPDATED_AT_TABLES:
        op.execute(f"create trigger trg_{t}_updated_at before update on {t} for each row execute function set_updated_at()")

    # Immutability: skill content versions (review fields may change), published workflow versions, event journal.
    op.execute("""
        create function protect_skill_version() returns trigger language plpgsql as $$
        begin
          if new.skill_id <> old.skill_id or new.version <> old.version or new.body <> old.body
             or new.body_sha256 <> old.body_sha256 or new.frontmatter <> old.frontmatter then
            raise exception 'skill versions are immutable; create a new version';
          end if;
          return new;
        end $$""")
    op.execute("create trigger trg_skill_versions_immutable before update on skill_versions "
               "for each row execute function protect_skill_version()")
    op.execute("""
        create function reject_update() returns trigger language plpgsql as $$
        begin raise exception 'rows in % are immutable', tg_table_name; end $$""")
    for t in ("workflow_versions", "run_events"):
        op.execute(f"create trigger trg_{t}_immutable before update on {t} for each row execute function reject_update()")

    # Single system_limits row with NULL ceilings: nothing invented; runs fail closed until an admin sets values.
    op.execute("insert into system_limits (id) values (1) on conflict do nothing")


def downgrade() -> None:
    op.drop_constraint("fk_workflows_published_version", "workflows", type_="foreignkey")
    op.drop_constraint("fk_skills_current_version", "skills", type_="foreignkey")
    op.drop_table('skill_files')
    op.drop_table('agent_skills')
    op.drop_table('workflow_step_agents')
    op.drop_table('workflow_edges')
    op.drop_table('skill_versions')
    op.drop_table('workflow_steps')
    op.drop_table('skills')
    op.drop_table('agent_tools')
    op.drop_table('tool_invocations')
    op.drop_table('run_steps')
    op.drop_table('run_events')
    op.drop_table('run_checkpoints')
    op.drop_table('run_agent_sessions')
    op.drop_table('human_requests')
    op.drop_table('budget_usage')
    op.drop_table('background_jobs')
    op.drop_table('artifacts')
    op.drop_table('agents')
    op.drop_table('runs')
    op.drop_table('project_settings')
    op.drop_table('llm_models')
    op.drop_table('workflow_versions')
    op.drop_table('tools')
    op.drop_table('llm_configurations')
    op.drop_table('workflows')
    op.drop_table('secret_refs')
    op.drop_table('system_limits')
    op.drop_table('workflow_types')
    op.drop_table('outbox_events')
    op.execute("drop function if exists protect_skill_version() cascade")
    op.execute("drop function if exists reject_update() cascade")
