"""The island's third-party code is vendored, pinned and checksummed.

Phase 0 of plan.md turns on one property: **nothing the island executes comes
from a third party at runtime**. The island runs unsandboxed in the app's DOM, so
a CDN that can rewrite the module graph (esm.sh rewrites it per request, which is
why SRI was impossible there) holds the same privileges as the app.

These tests are the guard rail, and they run offline: `--check` verifies the
committed tree against the manifest hashes rather than re-downloading anything.
"""

import json
import re

import pytest

import tools.vendor_ui as vendor_ui

SPECIFIER = re.compile(r"""(?:\bfrom|\bimport)\s*\(?\s*["']([^"']+)["']""")
UI_FILES = ("ui/map_math.js", "ui/map_component.js", "map_view.py")


def test_the_vendored_tree_matches_its_manifest():
    """Hashes, presence and bare specifiers — the same check CI runs."""
    assert vendor_ui.problems() == []


def test_every_pinned_package_is_a_real_pin():
    """A pin without a version is how a "pinned" dependency drifts."""
    for pin in vendor_ui.PINS:
        assert re.fullmatch(r"\d+\.\d+\.\d+", pin.version), pin
        assert pin.files, pin


def test_the_manifest_records_where_every_file_came_from():
    document = json.loads(vendor_ui.MANIFEST.read_text(encoding="utf-8"))
    assert document["schema"] == vendor_ui.MANIFEST_SCHEMA
    for entry in document["files"]:
        assert entry["package"] and entry["version"]
        assert len(entry["sha256"]) == 64
        assert entry["bytes"] > 0


@pytest.mark.parametrize("relative", UI_FILES)
def test_no_cdn_reference_survives_in_the_island(relative):
    """The regression this whole exercise exists to prevent.

    `ui/` and `map_view.py` used to *load* from unpkg and esm.sh; if one comes
    back, the files are silently un-vendored again and no other test notices. The
    pattern is a URL, not a bare word: naming the old CDN in a comment that
    explains this history is documentation, not a dependency.
    """
    text = (vendor_ui.ROOT / relative).read_text(encoding="utf-8")
    for cdn in ("esm.sh", "unpkg.com", "jsdelivr.net", "cdnjs.cloudflare.com"):
        loaded = re.search(rf"""(?:https?:)?//[^\s"'`]*{re.escape(cdn)}""", text)
        assert not loaded, f"{relative} still loads from {cdn}: {loaded.group(0)}"


def test_the_island_imports_only_what_was_vendored():
    """Every module the island imports by name must exist in static/vendor."""
    text = (vendor_ui.ROOT / "ui" / "map_component.js").read_text(encoding="utf-8")
    imported = {name for name in re.findall(r'vendored\("([^"]+)"\)', text)}
    assert imported, "the island should import its libraries through vendored()"
    available = {path.name for path in vendor_ui.OUT_DIR.iterdir()}
    for name in sorted(imported):
        assert name in available, f"{name} is imported but not vendored"


def test_the_stylesheet_is_served_same_origin():
    """A <link> left pointing at a CDN is the same exposure as a script tag."""
    text = (vendor_ui.ROOT / "map_view.py").read_text(encoding="utf-8")
    assert "/app/static/vendor/maplibre-gl.css" in text
