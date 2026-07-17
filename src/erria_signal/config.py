"""Runtime configuration for the PoC."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data" / "samples"
DEFAULT_DB_PATH = PROJECT_ROOT / "erria.db"

CLAUDE_MODEL = os.environ.get("ERRIA_CLAUDE_MODEL", "claude-opus-4-8")


def anthropic_key_present() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))
