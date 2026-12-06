#!/usr/bin/env python
"""Rasterise the app icons from the SVGs beside them (ADR 0023).

    python tools/make_icons.py          # write the PNGs
    python tools/make_icons.py --check  # every icon exists at its declared size

The PNGs are committed, so neither the app nor CI needs a rasteriser — this is how
they are regenerated when the artwork changes. ``rsvg-convert`` is preferred (it is
the only one of the usual three that renders SVG properly); ImageMagick is the
fallback, and its absence is a clear error rather than a half-written icon set.

The icon sizes are not arbitrary: 192 and 512 are what Chrome asks for before it
will install, 180 is the apple-touch-icon iOS uses on the home screen, and the
maskable one exists because Android crops non-maskable icons into its own shape.
"""

import argparse
import pathlib
import shutil
import struct
import subprocess

ICONS = pathlib.Path(__file__).resolve().parent.parent / "static" / "icons"

# (source svg, output png, pixels)
RENDERS = (
    ("icon.svg", "icon-192.png", 192),
    ("icon.svg", "icon-512.png", 512),
    ("icon-maskable.svg", "icon-maskable-512.png", 512),
    ("icon.svg", "apple-touch-icon-180.png", 180),
)


def rasterise(source, target, size):
    """Render one SVG to one PNG with whatever is installed."""
    if shutil.which("rsvg-convert"):
        subprocess.run(
            [
                "rsvg-convert",
                "--width",
                str(size),
                "--height",
                str(size),
                "--output",
                str(target),
                str(source),
            ],
            check=True,
        )
        return
    for command in ("magick", "convert"):
        if shutil.which(command):
            subprocess.run(
                ["command", str(source), "-resize", f"{size}x{size}", str(target)],
                check=True,
            )
            return
    raise SystemExit(
        "no SVG rasteriser found: install librsvg (rsvg-convert) or ImageMagick"
    )


def png_size(path):
    """(width, height) straight out of the PNG header — no image library needed."""
    with path.open("rb") as handle:
        header = handle.read(24)
    if header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise ValueError(f"{path} is not a PNG")
    return struct.unpack(">II", header[16:24])


def check():
    """Every icon present, and the size the manifest promises."""
    problems = []
    for _source, name, size in RENDERS:
        target = ICONS / name
        if not target.exists():
            problems.append(f"{name} is missing (run tools/make_icons.py)")
            continue
        found = png_size(target)
        if found != (size, size):
            problems.append(f"{name} is {found[0]}x{found[1]}, not {size}x{size}")
    for problem in problems:
        print(f"FAIL {problem}")
    if not problems:
        print(f"{len(RENDERS)} icons present at their declared sizes")
    return 1 if problems else 0


def build():
    for source_name, name, size in RENDERS:
        source = ICONS / source_name
        if not source.exists():
            raise SystemExit(f"{source} is missing")
        rasterise(source, ICONS / name, size)
        print(f"wrote {name} ({size}x{size})")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify the committed PNGs instead of rendering them",
    )
    args = parser.parse_args(argv)
    return check() if args.check else build()


if __name__ == "__main__":
    raise SystemExit(main())
