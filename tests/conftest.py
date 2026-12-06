"""Bind every pytest module in this tree to one dedicated database.

The application reads GLASSDRAW_DB once, at import time, so this must run
before any backend module is imported.  Keeping the tests on their own file
also means the smoke suite and the incident-reproduction suite never race for
the same rows.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DB = ROOT / "data" / "f15_test.db"

os.environ["GLASSDRAW_DB"] = str(TEST_DB)
if TEST_DB.exists():
    TEST_DB.unlink()

# Bind backend.config.DB_PATH now; later env changes must not move the tests
# onto a different file mid-run.
import backend.config  # noqa: E402,F401
