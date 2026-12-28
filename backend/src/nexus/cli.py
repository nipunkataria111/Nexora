"""Operator CLI. `admin bootstrap` is the ONLY way the first administrator is created: explicit, audited, idempotent,
keyed on the immutable Entra subject (never an e-mail), and refused if the identity is already a system admin."""

import argparse
import asyncio
import secrets as pysecrets
import sys
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from nexus.application import audit_service
from nexus.application.identity_service import holds_platform_admin, lock_system_admins
from nexus.application.ports import SecretNotFoundError, SecretStore
from nexus.core.config import get_settings
from nexus.infrastructure.auth.jwt_validator import canonical_issuer
from nexus.infrastructure.db.safety import verify_settings


async def bootstrap_admin(conn, *, issuer: str, subject: str, tenant: str | None, display_name: str) -> tuple[UUID, bool]:
    """Returns (user_id, created_or_changed). Runs in one transaction."""
    await lock_system_admins(conn)
    row = (
        await conn.execute(
            text("select user_id from user_identities where issuer = :i and subject = :s"), {"i": issuer, "s": subject}
        )
    ).first()
    if row:
        uid = row[0]
        await conn.execute(
            text(
                "update users set status = 'approved', approved_at = coalesce(approved_at, now()), "
                "authz_epoch = authz_epoch + 1 where id = :u"
            ),
            {"u": uid},
        )
    else:
        uid = (
            await conn.execute(
                text("insert into users (display_name, status, approved_at) values (:n, 'approved', now()) returning id"),
                {"n": display_name},
            )
        ).scalar_one()
        await conn.execute(
            text("insert into user_identities (user_id, issuer, subject, tenant_id) values (:u,:i,:s,:t)"),
            {"u": uid, "i": issuer, "s": subject, "t": tenant},
        )
    if await holds_platform_admin(conn, uid):
        await conn.commit()
        return uid, False
    await conn.execute(
        text("""
        insert into system_role_assignments (user_id, role_id) select :u, role_id from role_designations
        where designation = 'platform_bootstrap'"""),
        {"u": uid},
    )
    await audit_service.record(
        conn,
        actor=None,
        action="admin.bootstrap",
        target_type="user",
        target_id=str(uid),
        details={"issuer": issuer, "subject": subject},
        actor_kind="system",
    )
    await conn.commit()
    return uid, True


async def _run(args: argparse.Namespace) -> int:
    s = get_settings()
    verify_settings(s)
    engine = create_async_engine(s.database_url("postgresql+asyncpg"))
    try:
        async with engine.connect() as conn:
            uid, changed = await bootstrap_admin(
                conn,
                issuer=canonical_issuer(args.issuer, args.tenant) if args.tenant else args.issuer,
                subject=args.subject,
                tenant=args.tenant,
                display_name=args.display_name,
            )
        print(f"{'granted system_admin to' if changed else 'already system_admin:'} user {uid}")
        return 0
    finally:
        await engine.dispose()


async def init_checkpoint_key(store: SecretStore, name: str) -> bool:
    """Create a named platform secret if absent. NEVER overwrites (the old `checkpoint-hmac` still verifies earlier
    checkpoints, the API pepper still validates issued keys). The value is never printed."""
    try:
        await store.get(name)
        return False
    except SecretNotFoundError:
        await store.put(name, pysecrets.token_hex(32))
        return True


def validate_anthropic(
    *, llm_config: str, model: str, check_config: bool, confirm: bool, only: list[str] | None, out=print
) -> int:
    """Real-API validation (see nexus/maf/anthropic_probe.py). Exit codes: 0 every check passed, 1 a check failed, 2 not run
    (configuration problem or no confirmation). It never prints the key or any provider text, and without `confirm` it never
    touches the network."""
    from nexus.core.config import get_settings
    from nexus.maf import anthropic_probe as ap

    settings = get_settings()
    cfg, problems = asyncio.run(ap.load_probe_settings(settings, llm_config, model))
    make = ap.real_egress_factory(settings)
    if cfg is not None:
        problems = ap.config_problems(cfg, make)
    for p in problems:
        out(f"CONFIG: {p}")
    if problems:
        return 2
    if only and (unknown := [n for n in only if n not in ap.ORDER]):
        out(f"unknown check(s): {', '.join(unknown)}; available: {', '.join(ap.ORDER)}")
        return 2
    if cfg is None:  # unreachable: no problems implies a target
        return 2
    if check_config:
        out(f"configuration OK for model '{cfg.anthropic_model_id}' at {cfg.anthropic_base_url}; no network calls were made")
        return 0
    if not confirm:
        out("This sends a few small real requests (tiny max_tokens) to the Anthropic API with YOUR key; the cost is negligible.")
        out("Nothing was sent. Re-run with --confirm-real-calls to proceed, or --check-config to validate configuration only.")
        return 2
    results = asyncio.run(ap.run_all(ap.Probe(cfg, make), only))
    for r in results:
        out(r.line())
    summary, code = ap.summarise(results)
    out(summary)
    return code


def reencrypt_credentials(out=print) -> int:
    """Re-encrypts under the active key (first entry). Prints counts only. Run after adding a new key in FIRST position, then the
    old key can be removed from CREDENTIAL_ENCRYPTION_KEYS."""
    from nexus.application.llm_service import reencrypt_all
    from nexus.application.mcp_store import reencrypt_credentials as reencrypt_mcp
    from nexus.infrastructure.secrets.crypto import AesGcmCredentialCipher, cipher_from_settings

    settings = get_settings()
    cipher = cipher_from_settings(settings)
    if not isinstance(cipher, AesGcmCredentialCipher):
        out("CREDENTIAL_ENCRYPTION_KEYS is not set: nothing to do")
        return 2
    verify_settings(settings)

    async def go() -> int:
        engine = create_async_engine(settings.database_url("postgresql+asyncpg"))
        try:
            async with engine.connect() as c:
                sealed = await reencrypt_mcp(c, cipher)
                return sealed + await reencrypt_all(c, cipher)  # commits both
        finally:
            await engine.dispose()

    n = asyncio.run(go())
    out(f"re-encrypted {n} credential(s) under key '{cipher.active_key_id}'")
    return 0


def resign_checkpoints_cmd(out=print) -> int:
    """Re-sign every checkpoint this node can verify under the ACTIVE key. Prints counts only."""
    from nexus.bootstrap import default_secret_store
    from nexus.maf.checkpoint_keys import CheckpointKeyUnavailableError, load_checkpoint_keyring
    from nexus.maf.checkpoints import resign_checkpoints

    settings = get_settings()
    verify_settings(settings)

    async def go() -> int:
        try:
            keys = await load_checkpoint_keyring(settings, default_secret_store(settings))
        except CheckpointKeyUnavailableError:
            out("CREDENTIAL_ENCRYPTION_KEYS is not set: nothing to do")
            return 2
        engine = create_async_engine(settings.database_url("postgresql+asyncpg"))
        try:
            n = await resign_checkpoints(engine, keys)
        finally:
            await engine.dispose()
        out(
            f"checkpoints under key '{keys.active_key_id}': {n['resigned']} re-signed, {n['current']} already current, "
            f"{n['unverifiable']} not verifiable here (left unchanged)"
        )
        return 0

    return asyncio.run(go())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="nexus")
    sub = p.add_subparsers(dest="group", required=True)
    admin = sub.add_parser("admin").add_subparsers(dest="cmd", required=True)
    b = admin.add_parser("bootstrap", help="grant system_admin to an Entra identity (by immutable subject)")
    b.add_argument("--issuer", required=True)
    b.add_argument("--subject", required=True, help="Entra object id (oid); NOT an e-mail address")
    b.add_argument("--tenant")
    b.add_argument("--display-name", default="bootstrap administrator")
    creds = sub.add_parser("credentials").add_subparsers(dest="cmd", required=True)
    creds.add_parser(
        "reencrypt",
        help="key rotation: re-encrypt LLM credentials and re-sign checkpoints under the active CREDENTIAL_ENCRYPTION_KEYS entry",
    )
    keys = sub.add_parser("keys").add_subparsers(dest="cmd", required=True)
    keys.add_parser("init-checkpoint", help="OLD signing secret, verify only: not needed for new installations")
    keys.add_parser("resign-checkpoints", help="key rotation: re-sign checkpoints under the active key")
    keys.add_parser(
        "init-api-pepper",
        help="create the API-key pepper if it does not exist (never overwrites: replacing it invalidates every issued key)",
    )
    demo = sub.add_parser("demo").add_subparsers(dest="cmd", required=True)
    d = demo.add_parser("seed", help="local demo only: make the demo user administrator and create sample data")
    d.add_argument("--llm-config", help="also give the sample agents a model: the name of an existing LLM configuration")
    d.add_argument("--model", help="the model id to use with --llm-config")
    d.add_argument("--context-tokens", type=int, help="the context size of the model, when the provider does not report it")
    v = sub.add_parser("validate-anthropic", help="validate the Anthropic integration against the REAL API (run by a person)")
    v.add_argument("--llm-config", required=True, help="name or id of the Anthropic LLM configuration (key stored via the API)")
    v.add_argument("--model", required=True, help="model id to validate (not hardcoded)")
    v.add_argument("--check-config", action="store_true", help="validate the stored configuration only; makes no network call")
    v.add_argument("--confirm-real-calls", action="store_true", help="required to actually call the Anthropic API")
    v.add_argument("--only", nargs="+", help="run only these checks")
    args = p.parse_args(argv)
    if args.group == "demo":
        from nexus.demo import seed

        settings = get_settings()
        verify_settings(settings)
        return asyncio.run(seed(settings, llm_config=args.llm_config, model=args.model, context_tokens=args.context_tokens))
    if args.group == "validate-anthropic":
        return validate_anthropic(
            llm_config=args.llm_config,
            model=args.model,
            check_config=args.check_config,
            confirm=args.confirm_real_calls,
            only=args.only,
        )
    if args.group == "credentials":
        return reencrypt_credentials() or resign_checkpoints_cmd()  # both depend on the keyring being rotated
    if args.group == "keys":
        if args.cmd == "resign-checkpoints":
            return resign_checkpoints_cmd()
        from nexus.bootstrap import default_secret_store

        settings = get_settings()
        if args.cmd == "init-api-pepper":
            made = asyncio.run(init_checkpoint_key(default_secret_store(settings), settings.api_key_pepper_secret_name))
            print("API-key pepper created" if made else "API-key pepper already exists; left unchanged")
            return 0
        created = asyncio.run(init_checkpoint_key(default_secret_store(settings), settings.checkpoint_hmac_secret_name))
        print("checkpoint signing key created" if created else "checkpoint signing key already exists; left unchanged")
        return 0
    if "@" in args.subject:
        print("refusing: --subject must be the immutable object id, not an e-mail address", file=sys.stderr)
        return 2
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
