"""Test-suite bootstrap: make the project modules importable from tests/."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _clear_streamlit_cache():
    """Stop st.cache_data from leaking state between tests."""
    yield
    try:
        from streamlit import cache_data
    except ImportError:
        return
    cache_data.clear()
