import os
import sys
from pathlib import Path

import pytest


os.environ.setdefault("ENABLE_EVAL_HOOKS", "true")
os.environ.setdefault("DELLIVERY_DB", "/tmp/dellivery-pytest-import.sqlite3")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "dellivery.sqlite3")
    server.init_db()
    with server.db() as connection:
        for table in ("conversations", "messages", "timeline", "operations", "optouts"):
            connection.execute(f"DELETE FROM {table}")
    server.TMS_KEYS.clear()
    server.TMS_OVERRIDES.clear()
    server.LIMITER.times.clear()
    yield
