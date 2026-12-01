"""The core package must be usable without pulling in Streamlit."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_core_imports_without_streamlit():
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT), env.get("PYTHONPATH", "")]
    ).strip(os.pathsep)
    code = "import sys, core; print('streamlit' in sys.modules)"
    output = subprocess.check_output(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        env=env,
        text=True,
    )

    assert output.strip() == "False"


def test_core_exposes_the_engine_surface():
    import core

    for name in (
        "get_route",
        "plan_fuel_stops",
        "fetch_incidents",
        "avoid_polygons",
        "get_provider",
    ):
        assert hasattr(core, name), name
