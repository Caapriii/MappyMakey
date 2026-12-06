"""Vendor the island's browser dependencies, pinned and verified.

The island runs in the app's own DOM without a sandbox (ADR 0006), so every
script it imports runs with the full privileges of the page. Loading those from
a CDN means a third party — or anyone who can rewrite the ESM graph server-side —
can execute code there, and `esm.sh` rewrites specifiers per request, so SRI is
impossible for it. So the files are fetched once, pinned by version, checked
against the hash the npm registry publishes, and served same-origin.

No bundler: these three packages ship browser-ready ESM already. pmtiles is the
only one with a bare import (`fflate`), which is rewritten to the sibling file —
the same rewrite `esm.sh` was doing, done once and committed.

    python tools/vendor_ui.py            # fetch, verify, write static/vendor/
    python tools/vendor_ui.py --check    # verify what is on disk, fetch nothing

`--check` is what the test suite runs, so a tampered or stale vendor tree fails
in CI without needing network access.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import tarfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "static" / "vendor"
CACHE_DIR = ROOT / "var" / "vendor-cache"
REGISTRY = "https://registry.npmjs.org"
MANIFEST = OUT_DIR / "MANIFEST.json"
MANIFEST_SCHEMA = 1

# A module specifier that is not relative, absolute or a URL is a bare
# specifier: browsers cannot resolve it, so the island would fail at load with a
# blank map. Rewrites exist to eliminate them; this pattern proves it worked.
SPECIFIER = re.compile(r"""(?:\bfrom|\bimport)\s*\(?\s*["']([^"']+)["']""")


@dataclass(frozen=True)
class Pin:
    """One package, pinned to an exact version, with the files we actually serve."""

    package: str
    version: str
    # member path inside the tarball -> filename under static/vendor/
    files: dict[str, str]
    rewrites: tuple[tuple[str, str], ...] = ()
    # Bare specifiers that are acceptable *after* rewriting. Empty everywhere:
    # the point of this file is that the browser resolves everything locally.
    may_import: frozenset[str] = field(default_factory=frozenset)

    @property
    def tarball_name(self):
        return f"{self.package.split('/')[-1]}-{self.version}.tgz"


PINS = (
    Pin(
        "maplibre-gl",
        "6.20.0",
        files={
            "dist/maplibre-gl.mjs": "maplibre-gl.mjs",
            # The worker is fetched by the module itself, relative to its own
            # URL, so it must sit beside it.
            "dist/maplibre-gl-worker.mjs": "maplibre-gl-worker.mjs",
            "dist/maplibre-gl.css": "maplibre-gl.css",
        },
    ),
    Pin(
        "pmtiles",
        "4.5.0",
        files={"dist/esm/index.js": "pmtiles.mjs"},
        rewrites=(('from"fflate"', 'from"./fflate.mjs"'),),
    ),
    Pin(
        "@protomaps/basemaps",
        "5.7.2",
        files={"dist/esm/index.js": "basemaps.mjs"},
    ),
    Pin(
        "fflate",
        "0.8.2",
        files={"esm/browser.js": "fflate.mjs"},
    ),
)


class VendorError(RuntimeError):
    pass


def _get(url, timeout=60):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.read()
    except urllib.error.URLError as error:  # pragma: no cover - network
        raise VendorError(f"cannot reach {url}: {error}") from error


def registry_metadata(pin):
    """The version's registry document: tarball URL and published integrity."""
    raw = _get(f"{REGISTRY}/{pin.package.replace('/', '%2f')}/{pin.version}")
    doc = json.loads(raw)
    if doc.get("version") != pin.version:
        raise VendorError(f"{pin.package}: registry returned {doc.get('version')}")
    return doc


def cached_tarball(pin, doc):
    """Download the tarball once into var/, verified against the registry hash."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / pin.tarball_name
    if not path.exists():
        path.write_bytes(_get(doc["dist"]["tarball"]))
    digest = hashlib.sha512(path.read_bytes()).digest()
    published = doc["dist"].get("integrity", "")
    if published.startswith("sha512-") and published[7:] != base64.b64encode(digest).decode():
        raise VendorError(
            f"{pin.package}@{pin.version}: tarball hash does not match the "
            "registry's published integrity — refusing to vendor it"
        )
    return path


def extract_member(tarball, member_name):
    with tarfile.open(tarball, "r:gz") as archive:
        try:
            member = archive.getmember(f"package/{member_name}")
        except KeyError:
            raise VendorError(f"{member_name} is not in the tarball") from None
        handle = archive.extractfile(member)
        if handle is None:  # pragma: no cover - defensive
            raise VendorError(f"{member_name} is not a file")
        return handle.read()


def bare_specifiers(text, pin):
    """Bare module specifiers that survive the rewrites — must be empty."""
    return sorted(
        {
            spec
            for spec in SPECIFIER.findall(text)
            if not spec.startswith((".", "/", "http://", "https://", "data:"))
            and spec not in pin.may_import
        }
    )


def vendored_files(pin, doc=None):
    """{filename: bytes} for one package, rewrites applied and checked."""
    doc = doc or registry_metadata(pin)
    tarball = cached_tarball(pin, doc)
    out = {}
    for member, name in pin.files.items():
        raw = extract_member(tarball, member)
        if name.endswith((".mjs", ".js")):
            text = raw.decode("utf-8")
            for old, new in pin.rewrites:
                text = text.replace(old, new)
            left = bare_specifiers(text, pin)
            if left:
                raise VendorError(
                    f"{pin.package}/{member} still has bare specifiers {left}: "
                    "browsers cannot resolve them, add a rewrite to PINS"
                )
            raw = text.encode("utf-8")
        out[name] = raw
    return out


def build():
    """Fetch every pin; return (files, manifest entries). No writes."""
    files, entries = {}, []
    for pin in PINS:
        doc = registry_metadata(pin)
        for name, raw in vendored_files(pin, doc).items():
            files[name] = raw
            entries.append(
                {
                    "package": pin.package,
                    "version": pin.version,
                    "file": name,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "bytes": len(raw),
                }
            )
    return files, sorted(entries, key=lambda entry: entry["file"])


def write(files, entries):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, raw in files.items():
        (OUT_DIR / name).write_bytes(raw)
    document = {"schema": MANIFEST_SCHEMA, "files": entries}
    MANIFEST.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return document


def problems():
    """Everything wrong with the tree on disk, as sentences. Empty means good."""
    if not MANIFEST.exists():
        return [f"{MANIFEST.relative_to(ROOT)} is missing: run python tools/vendor_ui.py"]
    document = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if document.get("schema") != MANIFEST_SCHEMA:
        return [f"manifest schema is {document.get('schema')}, expected {MANIFEST_SCHEMA}"]

    found, listed = [], set()
    by_name = {name: pin for pin in PINS for name in pin.files.values()}
    for entry in document.get("files", []):
        name = entry["file"]
        listed.add(name)
        path = OUT_DIR / name
        if not path.exists():
            found.append(f"{name} is listed in the manifest but not on disk")
            continue
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            found.append(f"{name} does not match its manifest hash: re-run vendor_ui")
        if name.endswith((".mjs", ".js")):
            pin = by_name.get(name) or Pin("?", "?", {})
            for spec in bare_specifiers(raw.decode("utf-8"), pin):
                found.append(f"{name} imports the bare specifier {spec!r}")
    for missing in sorted(set(by_name) - listed):
        found.append(f"{missing} should be vendored but is not in the manifest")
    return sorted(found)


def unpinned():
    """Files in the manifest that the pins no longer produce."""
    if not MANIFEST.exists():
        return []
    document = json.loads(MANIFEST.read_text(encoding="utf-8"))
    pinned = {name for pin in PINS for name in pin.files.values()}
    return sorted(e["file"] for e in document.get("files", []) if e["file"] not in pinned)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify the committed tree offline instead of fetching it",
    )
    args = parser.parse_args(argv)

    if args.check:
        found = problems()
        for line in found:
            print(f"FAIL {line}")
        print("vendor tree is consistent" if not found else f"{len(found)} problem(s)")
        return 1 if found else 0

    files, entries = build()
    document = write(files, entries)
    for entry in document["files"]:
        print(
            f"{entry['file']:<26} {entry['package']}@{entry['version']} "
            f"{entry['bytes']:>9,} bytes"
        )
    print(f"wrote {len(document['files'])} files to {OUT_DIR.relative_to(ROOT)}")
    for name in unpinned():
        print(f"note: {name} is vendored but no longer pinned")
    return 0


if __name__ == "__main__":
    sys.exit(main())
