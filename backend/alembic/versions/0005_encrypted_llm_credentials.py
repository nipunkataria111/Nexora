"""LLM provider credentials encrypted in PostgreSQL: secret_refs holds EITHER a vault pointer OR an AES-256-GCM ciphertext

Revision ID: 0005
Revises: 0004

No plaintext column is added. Existing rows all keep their vault pointer (the check below is satisfied by them unchanged).
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("secret_refs", sa.Column("ciphertext", sa.LargeBinary(), nullable=True))
    op.add_column("secret_refs", sa.Column("encryption_key_id", sa.Text(), nullable=True))
    op.add_column("secret_refs", sa.Column("key_hint", sa.Text(), nullable=True))
    op.add_column("secret_refs", sa.Column("secret_updated_at", sa.DateTime(timezone=True), nullable=True))
    op.alter_column("secret_refs", "vault_secret_name", existing_type=sa.Text(), nullable=True)
    op.create_check_constraint(op.f("ck_secret_refs_one_storage"), "secret_refs",
                               "(vault_secret_name is null) <> (ciphertext is null)")
    op.create_check_constraint(op.f("ck_secret_refs_ciphertext_key_id"), "secret_refs",
                               "(ciphertext is null) = (encryption_key_id is null)")
    op.create_check_constraint(op.f("ck_secret_refs_key_hint_length"), "secret_refs",
                               "key_hint is null or length(key_hint) <= 4")


def downgrade() -> None:
    # Database-held credentials cannot be represented by the old schema (vault pointer only): refuse rather than lose them.
    op.execute("""
        do $$ begin
          if exists (select 1 from secret_refs where ciphertext is not null) then
            raise exception 'downgrade refused: secret_refs holds database-encrypted credentials; delete or re-enter them first';
          end if;
        end $$""")
    op.drop_constraint(op.f("ck_secret_refs_key_hint_length"), "secret_refs", type_="check")
    op.drop_constraint(op.f("ck_secret_refs_ciphertext_key_id"), "secret_refs", type_="check")
    op.drop_constraint(op.f("ck_secret_refs_one_storage"), "secret_refs", type_="check")
    op.alter_column("secret_refs", "vault_secret_name", existing_type=sa.Text(), nullable=False)
    op.drop_column("secret_refs", "secret_updated_at")
    op.drop_column("secret_refs", "key_hint")
    op.drop_column("secret_refs", "encryption_key_id")
    op.drop_column("secret_refs", "ciphertext")
