"""The frontend's generated files (action ids, test snapshot) must equal a fresh export from the database: if a migration changes the
catalogue and nobody regenerates, this fails. Regenerate with `python -m nexus.authz.export`."""

from nexus.authz import export


async def test_committed_frontend_artifacts_match_the_database(engine):
    async with engine.connect() as c:
        files = await export.build(c)
    stale = [str(p) for p, content in files.items() if not p.exists() or p.read_text(encoding="utf-8") != content]
    assert not stale, "stale (run `python -m nexus.authz.export`): " + ", ".join(stale)
