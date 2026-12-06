#!/usr/bin/env python
"""Installability, checked by the browser that has to agree (ADR 0023).

"Installable" is not a thing to judge by eye, and Lighthouse's PWA category no
longer exists to judge it for us. Chrome exposes the answer directly over DevTools:
`Page.getAppManifest` returns the manifest it parsed, and
`Page.getInstallabilityErrors` returns exactly what stops the app being installed —
an empty list is the pass condition.

    python tools/pwa_check.py
    python tools/pwa_check.py --cdp http://127.0.0.1:9222   # the visible window
    python tools/pwa_check.py --url http://127.0.0.1:8501

It also fetches every icon the manifest declares and checks the pixels match the
`sizes` string, because an icon that 404s or is 96x96 is the one install failure a
manifest validator will happily call valid.

Exits 0 when every check passes, 1 otherwise, 2 when Playwright is missing.
"""

import argparse
import json
import struct
import tempfile
import urllib.request

MANIFEST_URL = "/app/static/manifest.json"
# Everything a driver looks at before trusting an icon on their home screen.
HEAD_TAGS = (
    ("link", 'rel="manifest"'),
    ("link", 'rel="apple-touch-icon"'),
    ("meta", 'name="theme-color"'),
    ("meta", 'name="apple-mobile-web-app-capable"'),
    ("meta", 'name="viewport"'),
)


def png_size(data):
    """(width, height) from a PNG's IHDR, or None if it is not a PNG."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def run(url, executable, cdp=None, dump=False):
    from playwright.sync_api import sync_playwright

    results = []

    def check(label, actual, expected):
        ok = actual == expected
        results.append((ok, label, expected, actual))
        print(("PASS " if ok else "FAIL ") + label)
        if not ok:
            print(f"   expected: {expected!r}")
            print(f"   actual  : {actual!r}")

    with sync_playwright() as playwright:
        if cdp:
            browser = playwright.chromium.connect_over_cdp(cdp)
            page = browser.contexts[0].new_page()
            page.set_viewport_size({"width": 430, "height": 900})
        else:
            # A *persistent* context, not the default one: Chrome refuses to install
            # from an incognito profile, and Playwright's default context is one.
            # Without this the verdict is always `in-incognito` — a fact about the
            # harness, not about the app.
            profile = tempfile.mkdtemp(prefix="mm-pwa-check-")
            browser = playwright.chromium.launch_persistent_context(
                profile,
                executable_path=executable,
                args=["--disable-gpu-sandbox"],
                viewport={"width": 430, "height": 900},
            )
            page = browser.pages[0] if browser.pages else browser.new_page()
        page.goto(url, wait_until="domcontentloaded")
        # The island adds the head tags as the module runs; give it the same grace
        # the map gets, then ask Chrome what it thinks.
        page.wait_for_timeout(6000)

        session = page.context.new_cdp_session(page)

        # 1. The manifest: Chrome parsed ours, not somebody else's.
        manifest = session.send("Page.getAppManifest")
        if dump:
            print("--- Page.getAppManifest ---")
            print(json.dumps(manifest, indent=2)[:4000])
        check("Chrome found a manifest", bool(manifest.get("url")), True)
        check("the manifest has no errors", manifest.get("errors"), [])
        check(
            "it is the manifest the app ships",
            str(manifest.get("url", "")).endswith(MANIFEST_URL),
            True,
        )

        parsed = manifest.get("manifest") or {}
        # The raw file as served, because Chrome's parsed view drops `purpose` —
        # and "one of them is maskable" is exactly the field it drops.
        raw = json.loads(manifest.get("data") or "{}")
        root = url.rstrip("/") + "/"
        check("it names the app", parsed.get("name"), "MappyMakey")
        check("it starts at the app root", parsed.get("startUrl"), root)
        check("its scope is the whole app", parsed.get("scope"), root)
        check(
            "it installs as an app, not a tab",
            parsed.get("display"),
            "kStandalone",
        )

        # 2. The verdict: an empty list is installable.
        errors = session.send("Page.getInstallabilityErrors").get("installabilityErrors", [])
        check("Chrome would install it", [error.get("errorId") for error in errors], [])

        # 3. The head tags the manifest cannot supply (iOS, status bar, safe areas).
        for kind, attribute in HEAD_TAGS:
            found = page.evaluate(
                "(args) => Boolean(document.head.querySelector(args.kind + '[' + args.attr + ']'))",
                {"kind": kind, "attr": attribute},
            )
            check(f"head carries {kind}[{attribute}]", found, True)

        viewport = page.evaluate(
            "() => (document.head.querySelector('meta[name=viewport]') || {}).content || ''"
        )
        check("the viewport covers the safe areas", "viewport-fit=cover" in viewport, True)

        # 4. Every icon is really there, at the size the manifest promises.
        icons = parsed.get("icons") or []
        check("the manifest declares icons", len(icons) >= 3, True)
        check(
            "one of them is maskable (Android crops otherwise)",
            any("maskable" in str(icon.get("purpose") or "") for icon in raw.get("icons") or []),
            True,
        )
        for icon in icons:
            source = str(icon.get("url") or "")
            try:
                with urllib.request.urlopen(source, timeout=15) as response:
                    body = response.read()
                    status = response.status
            except Exception as error:  # noqa: BLE001 - a 404 is the finding
                check(f"{source.rsplit('/', 1)[-1]} is served", str(error), "200")
                continue
            name = source.rsplit("/", 1)[-1]
            check(f"{name} is served", status, 200)
            declared = str(icon.get("sizes") or "")
            width, height = (int(part) for part in declared.split("x")[0:2])
            check(f"{name} is {declared}", png_size(body), (width, height))

        if cdp:
            page.close()
        else:
            browser.close()

    failed = [row for row in results if not row[0]]
    print(f"{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8501")
    parser.add_argument(
        "--executable", default=None, help="browser binary for Playwright"
    )
    parser.add_argument(
        "--cdp",
        default=None,
        help="attach to a running browser, e.g. http://127.0.0.1:9222",
    )
    parser.add_argument(
        "--dump",
        action="store_true",
        help="print the manifest Chrome parsed (for a host that fails the checks)",
    )
    args = parser.parse_args(argv)
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("playwright is not installed: pip install playwright")
        return 2
    return run(args.url, args.executable, args.cdp, args.dump)


if __name__ == "__main__":
    raise SystemExit(main())
