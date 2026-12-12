"""Test bootstrap.

Set env vars before any app module is imported. The legacy SQLAlchemy fixtures
that used to live here were removed on purpose: ``pytest.ini`` collects only the
active ``jobpipeline`` suite. The legacy tests still in ``tests/`` are kept as
reference and are not collected.
"""
from __future__ import annotations

import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="jsp-pytest-")
os.environ.setdefault("JSP_DATA_DIR", _tmp)
os.environ.setdefault("JSP_DATABASE_URL", f"sqlite:///{_tmp}/test.db")
