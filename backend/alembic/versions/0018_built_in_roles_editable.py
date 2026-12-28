"""built-in roles can be edited and deleted like any other role

Revision ID: 0018
Revises: 0017

The shipped roles were frozen by a database trigger (`trg_roles_protect`). The Roles screen now offers view / edit / delete on every role,
so the trigger goes. What keeps that safe is in the application (rbac_service): the grant-subset rule, "a role in use cannot be deleted",
"the role new administrators / project creators receive cannot be deleted" (`role_designations`, `on delete restrict`) and "an edit or delete
may not leave nobody able to administer the platform". `roles.built_in` stays: it only says the role shipped with the product.
"""
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("drop trigger if exists trg_roles_protect on roles")
    op.execute("drop function if exists protect_built_in_roles()")


def downgrade() -> None:
    op.execute("""
        create function protect_built_in_roles() returns trigger language plpgsql as $$
        begin
          if old.built_in then raise exception 'built-in roles are immutable'; end if;
          return coalesce(new, old);
        end $$""")
    op.execute("create trigger trg_roles_protect before update or delete on roles "
               "for each row execute function protect_built_in_roles()")
