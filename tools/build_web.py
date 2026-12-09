"""Build the web bundle an APK wraps: the island, its styles, and the bridge.

The assets are generated from the *same* Python that serves Streamlit — `_MAP_HTML`,
`component_css()`, `component_js()` — so the APK cannot drift from the PWA. The one
thing rewritten is the vendored stylesheet's path: Streamlit serves it from
`/app/static/vendor/`, and inside a webview it is a relative file (ADR 0033).

    python tools/build_web.py                # writes var/web
    npx cap sync android                     # then copy it into the native project
"""

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import map_view  # noqa: E402

OUT = ROOT / "var" / "web"
BRIDGE = ROOT / "web" / "bridge.js"

# Streamlit's URL prefix, resolved to a file next to the page.
VENDOR_PREFIX = "/app/static/vendor/"

INDEX = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0b1320">
<meta name="mm-api" content="{api}">
<!-- The island imports its vendored libraries from here instead of Streamlit's path. -->
<meta name="mm-vendor" content="vendor/">
<title>MappyMakey</title>
<link rel="stylesheet" href="vendor/maplibre-gl.css">
<link rel="stylesheet" href="app.css">
</head>
<body style="margin:0;background:#0e1116">
{markup}
<script type="module" src="bridge.js"></script>
</body>
</html>
"""


def build(directory=OUT, api=""):
    """Write the page, the bundle, the styles and the vendored files."""
    target = Path(directory)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)

    markup = map_view._MAP_HTML.replace(VENDOR_PREFIX, "vendor/")
    (target / "index.html").write_text(
        INDEX.format(api=api, markup=markup), encoding="utf-8"
    )
    (target / "bundle.mjs").write_text(map_view.component_js(), encoding="utf-8")
    (target / "app.css").write_text(map_view.component_css(), encoding="utf-8")
    shutil.copy2(BRIDGE, target / "bridge.js")
    shutil.copytree(ROOT / "static" / "vendor", target / "vendor")
    shutil.copytree(ROOT / "static" / "icons", target / "icons")
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", default=str(OUT))
    parser.add_argument(
        "--api",
        default="",
        help="API base baked into the page (empty means ?api= must be given)",
    )
    args = parser.parse_args(argv)
    target = build(args.dir, args.api)
    size = sum(path.stat().st_size for path in target.rglob("*") if path.is_file())
    print(f"wrote {target}  ({size / 1024:.0f} kB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
