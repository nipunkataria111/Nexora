from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.api.deps import authenticated_claims, authn_only_marker, get_conn
from nexus.api.schemas import ApiModel
from nexus.application import identity_service
from nexus.infrastructure.auth.jwt_validator import Claims

router = APIRouter(tags=["me"])


def _contact_email(claims: Claims) -> str | None:
    """The sign-in address from the token (contact attribute only, never an identity key), trimmed; None when absent."""
    return (claims.email or "").strip() or None


class MembershipOut(ApiModel):
    project_id: UUID
    roles: list[str]
    permissions: list[str]


class MeOut(ApiModel):
    user_id: UUID
    status: str
    display_name: str
    system_roles: list[str]
    is_platform_admin: bool
    memberships: list[MembershipOut]


@router.get("/me", response_model=MeOut, dependencies=[Depends(authn_only_marker)])
async def me(
    request: Request, claims: Claims = Depends(authenticated_claims), conn: AsyncConnection = Depends(get_conn)
) -> MeOut:
    """The ONLY place a user row is created (JIT, status 'pending'). Pending users may call this endpoint.
    The DEFAULT_ADMIN_EMAIL account is approved and made system administrator here."""
    async with conn.begin():
        row = (
            await conn.execute(
                text("select user_id from user_identities where issuer=:i and subject=:s"),
                {"i": claims.issuer, "s": claims.subject},
            )
        ).first()
        if row is None:
            uid = (
                await conn.execute(
                    text(
                        "insert into users (display_name, email) values (:n, "
                        "case when exists (select 1 from users where lower(email) = lower(cast(:e as text))) "
                        "then null else cast(:e as text) end) returning id"
                    ),
                    {"n": claims.display_name or "unknown", "e": _contact_email(claims)},
                )
            ).scalar_one()
            await conn.execute(
                text(
                    "insert into user_identities (user_id, issuer, subject, tenant_id) "
                    "values (:u, :i, :s, :t) on conflict (issuer, subject) do nothing"
                ),
                {"u": uid, "i": claims.issuer, "s": claims.subject, "t": claims.tenant_id},
            )
            row = (
                await conn.execute(
                    text("select user_id from user_identities where issuer=:i and subject=:s"),
                    {"i": claims.issuer, "s": claims.subject},
                )
            ).first()
        user_id = row[0]
        admin_email = request.app.state.settings.default_admin_email.strip().lower()
        if admin_email and (claims.login_name or "").lower() == admin_email:
            await identity_service.ensure_default_admin(conn, user_id)
        await conn.execute(text("update users set last_login_at = now() where id = :u"), {"u": user_id})
        # Backfill the contact address for accounts created before it was stored (never overwrites; skips an address
        # another account already holds, since lower(email) is unique).
        email = _contact_email(claims)
        if email:
            await conn.execute(
                text(
                    "update users set email = cast(:e as text) where id = :u and email is null "
                    "and not exists (select 1 from users o where lower(o.email) = lower(cast(:e as text)))"
                ),
                {"u": user_id, "e": email},
            )
        u = (await conn.execute(text("select status, display_name from users where id = :u"), {"u": user_id})).one()
        sys_roles = [
            r[0]
            for r in (
                await conn.execute(
                    text(
                        "select r.name from system_role_assignments sa join roles r on r.id = sa.role_id where sa.user_id = :u "
                        "order by r.name"
                    ),
                    {"u": user_id},
                )
            ).all()
        ]
        is_platform_admin = bool(
            (
                await conn.execute(
                    text("""
            select u.status = 'approved' and exists (select 1 from system_role_assignments sa join role_permissions rp on rp.role_id = sa.role_id
                join permissions p on p.id = rp.permission_id where sa.user_id = u.id and p.kind = 'platform_exception')
            from users u where u.id = :u"""),
                    {"u": user_id},
                )
            ).scalar()
        )
        mem = (
            await conn.execute(
                text("""
            select m.project_id, coalesce(array_agg(distinct r.name) filter (where r.name is not null), '{}'),
                   coalesce(array_agg(distinct p.code) filter (where p.code is not null), '{}')
            from project_memberships m join projects pr on pr.id = m.project_id and pr.deleted_at is null
            left join project_member_roles mr on mr.membership_id = m.id left join roles r on r.id = mr.role_id
            left join role_permissions rp on rp.role_id = r.id left join permissions p on p.id = rp.permission_id
            where m.user_id = :u and m.status = 'active' group by m.project_id order by m.project_id"""),
                {"u": user_id},
            )
        ).all()
    return MeOut(
        user_id=user_id,
        status=u[0],
        display_name=u[1],
        system_roles=sys_roles,
        is_platform_admin=is_platform_admin,
        memberships=[MembershipOut(project_id=m[0], roles=sorted(m[1]), permissions=sorted(m[2])) for m in mem],
    )
