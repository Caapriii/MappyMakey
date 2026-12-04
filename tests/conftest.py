"""Test-suite bootstrap: make the project modules importable from tests/."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _isolate_usage_db(tmp_path, monkeypatch):
    """Keep provider accounting out of the repo during tests."""
    monkeypatch.setenv("MAPPYMAKEY_USAGE_DB", str(tmp_path / "usage.db"))


@pytest.fixture(autouse=True)
def _clear_streamlit_cache():
    """Stop st.cache_data from leaking state between tests."""
    yield
    try:
        from streamlit import cache_data
    except ImportError:
        return
    cache_data.clear()
