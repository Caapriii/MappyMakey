"""Installability as data: the manifest, the icons, and the tags that point at them.

The browser half of this is `tools/pwa_check.py` — Chrome's own verdict, including
`Page.getInstallabilityErrors`. These are the facts that need no browser, and the
ones that go wrong silently: an icon that is not the size it claims, a splash
colour that has drifted away from the map, a manifest path that no longer matches
the file on disk (ADR 0023).
"""

import json
import re
import struct
from pathlib import Path

import map_view

ROOT = Path(map_view.__file__).resolve().parent
MANIFEST = ROOT / "static" / "manifest.json"
ICONS = ROOT / "static" / "icons"


def _manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _icon_path(src):
    """`/app/static/icons/x.png` → the file on disk."""
    return ROOT / src.lstrip("/").replace("app/static/", "static/", 1)


def _png_size(path):
    header = path.read_bytes()[:24]
    assert header[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is not a PNG"
    return struct.unpack(">II", header[16:24])


def _token(name):
    css = (ROOT / "ui" / "tokens.css").read_text(encoding="utf-8")
    match = re.search(rf"{re.escape(name)}:\s*([^;]+);", css)
    assert match, f"{name} is not in tokens.css"
    return match.group(1).strip()


def test_the_manifest_says_the_things_chrome_insists_on():
    manifest = _manifest()

    assert manifest["name"] == "MappyMakey"
    assert manifest["short_name"]  # Android's label under the icon
    # Both are the app root. The manifest is served from /app/static, so scope has
    # to be widened explicitly — otherwise start_url falls outside it and Chrome
    # rejects the manifest with start-url-not-valid (measured: it does accept it).
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    assert manifest["orientation"] == "portrait"


def test_every_declared_icon_is_the_size_it_claims():
    for icon in _manifest()["icons"]:
        path = _icon_path(icon["src"])
        assert path.exists(), f"{icon['src']} is declared but missing"
        width, height = (int(part) for part in icon["sizes"].split("x"))
        assert _png_size(path) == (width, height), f"{path.name} is not {icon['sizes']}"


def test_the_icon_set_covers_a_phone_home_screen():
    manifest = _manifest()
    sizes = [icon["sizes"] for icon in manifest["icons"]]
    purposes = [str(icon.get("purpose") or "") for icon in manifest["icons"]]

    assert "192x192" in sizes and "512x512" in sizes
    # Android crops a non-maskable icon into its own shape; without one the mark
    # loses its corners on most launchers.
    assert any("maskable" in purpose for purpose in purposes)
    # iOS reads this one and ignores the manifest's icons before 16.4.
    assert (ICONS / "apple-touch-icon-180.png").exists()


def test_the_colours_in_the_manifest_are_the_app_colours():
    """Drift here is invisible until the launch splash is the wrong black."""
    manifest = _manifest()

    assert manifest["background_color"] == _token("--mm-map-bg")
    assert manifest["theme_color"] == _token("--mm-hud")


def test_the_head_tags_are_installed_before_anything_mounts():
    # First in the composition: the viewport rewrite has to land before the island
    # measures the screen, and the manifest link before Chrome looks for it.
    assert map_view.ISLAND_JS[0] == "pwa.js"

    pwa = (ROOT / "ui" / "pwa.js").read_text(encoding="utf-8")
    for tag in ("manifest.json", "apple-touch-icon", "theme-color", "viewport-fit=cover"):
        assert tag in pwa


def test_the_manifest_is_announced_at_the_path_it_is_served_from():
    """The island links it by URL, so the two cannot be edited apart."""
    pwa = (ROOT / "ui" / "pwa.js").read_text(encoding="utf-8")

    assert 'href: "/app/static/manifest.json"' in pwa
    assert MANIFEST.exists()
