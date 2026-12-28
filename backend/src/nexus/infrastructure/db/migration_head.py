from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


@lru_cache
def code_head() -> str:
    root = Path(__file__).resolve().parents[4]  # project root containing alembic/
    cfg = Config()
    cfg.set_main_option("script_location", str(root / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head() or ""
