import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from erria_signal.llm import MockBackend  # noqa: E402
from erria_signal.pipeline import run_pipeline  # noqa: E402

DATA_DIR = ROOT / "data" / "samples"


@pytest.fixture(scope="session")
def pipeline_db(tmp_path_factory):
    """Run the full pipeline once (mock backend) and share the SQLite output."""
    db_path = tmp_path_factory.mktemp("db") / "erria_test.db"
    summary = run_pipeline(DATA_DIR, db_path, backend=MockBackend())
    return db_path, summary
