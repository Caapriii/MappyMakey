"""Audit the running app's UI: hit sizes, contrast, clipping, geometry.

Complements ``tools/nav_check.py``. That one drives a *synthetic* route through the
harness and asserts what a driver would read; this one drives the **real app** —
a geolocated plan through whatever routing and traffic providers are configured —
and measures what the screen is actually made of: how big the tappable things are,
whether text meets WCAG AA on the surface it is drawn on, whether anything is
clipped, and whether the floating chrome (rail, credit, panel) has given way to
each other at every state.

    streamlit run app.py            # in another shell, with providers configured
    python tools/ui_audit.py --executable /opt/helium-browser-bin/helium
    open var/ui-audit/              # one PNG and one JSON per state

Each state prints PASS/FAIL lines for the thresholds below and the run exits 1 if
any fail, so it can be run before a release alongside the other checks. It needs a
routing provider: a plan is how the trip states are reached at all.
"""

import argparse
import json
import pathlib
import sys

DEFAULT_APP = "http://127.0.0.1:8501"
DEFAULT_OUT = "var/ui-audit"

# A thumb, not a pixel: WCAG 2.2 AA asks for 24 px, and Apple and Google both ask
# for 44-48. The chrome is built to 48 (--mm-tap), so anything of ours under 44 is
# a place where the design's own promise was not kept.
MIN_TAP = 44
# WCAG AA: 4.5:1 for body text, 3:1 for large (>= 24 px, or >= 18.66 px bold).
MIN_CONTRAST = {False: 4.5, True: 3.0}

# One walk of the DOM across shadow boundaries, so a state costs one round trip and
# no element can be counted twice. The island is mounted in a shadow root, exactly
# as Streamlit mounts it, so every selector here has to cross that boundary.
SNAPSHOT = """() => {
  const walkAll = (root, acc) => {
    for (const element of root.querySelectorAll("*")) {
      acc.push(element);
      if (element.shadowRoot) walkAll(element.shadowRoot, acc);
    }
    return acc;
  };
  const q = (selector) => {
    const find = (root) => {
      const hit = root.querySelector(selector);
      if (hit) return hit;
      for (const element of root.querySelectorAll("*")) {
        if (element.shadowRoot) {
          const found = find(element.shadowRoot);
          if (found) return found;
        }
      }
      return null;
    };
    return find(document);
  };
  const rect = (element) => {
    const box = element.getBoundingClientRect();
    return {
      x: Math.round(box.x), y: Math.round(box.y),
      w: Math.round(box.width), h: Math.round(box.height),
      bottom: Math.round(box.bottom), right: Math.round(box.right),
    };
  };
  const parse = (value) => {
    const match = String(value).match(/rgba?\\(([^)]+)\\)/);
    if (!match) return null;
    const parts = match[1].split(",").map((part) => parseFloat(part));
    return { r: parts[0], g: parts[1], b: parts[2],
             a: parts.length > 3 ? parts[3] : 1 };
  };
  const lum = (colour) => {
    const channel = (value) => {
      const unit = value / 255;
      return unit <= 0.03928 ? unit / 12.92
        : Math.pow((unit + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * channel(colour.r) + 0.7152 * channel(colour.g)
      + 0.0722 * channel(colour.b);
  };
  const blend = (front, behind) => ({
    r: front.r * front.a + behind.r * (1 - front.a),
    g: front.g * front.a + behind.g * (1 - front.a),
    b: front.b * front.a + behind.b * (1 - front.a),
    a: 1,
  });
  // Translucent panels sit on other panels: composite the whole ancestor chain so
  // the ratio is measured against what the eye sees, not against rgba(0,0,0,0).
  const backing = (element) => {
    const chain = [];
    for (let node = element; node; node = node.parentElement) chain.unshift(node);
    let colour = { r: 14, g: 17, b: 22, a: 1 };
    for (const node of chain) {
      const own = parse(getComputedStyle(node).backgroundColor);
      if (own && own.a > 0) colour = blend(own, colour);
    }
    return colour;
  };
  const ratio = (front, behind) => {
    const back = backing(behind);
    const first = lum(blend(front, back));
    const second = lum(back);
    return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05);
  };
  const visible = (element) => {
    const style = getComputedStyle(element);
    if (style.display === "none" || style.visibility === "hidden") return false;
    return !element.closest("[hidden]");
  };

  const all = walkAll(document, []);
  const controls = [];
  const contrast = [];
  const clipped = [];
  const smallText = [];
  for (const element of all) {
    if (!visible(element)) continue;
    const box = rect(element);
    const style = getComputedStyle(element);
    if (element.matches(
      "button, a[href], input, select, textarea, summary, [role=button]")) {
      // The thing a thumb has to hit is the label when the input is inside one:
      // a 20 px checkbox wrapped in a 44 px label is a 44 px target.
      const target = element.closest("label") || element;
      const targetBox = rect(target);
      if (box.w && box.h) {
        controls.push({
          tag: element.tagName.toLowerCase(),
          role: element.getAttribute("data-role"),
          // Ours means "the island draws it". MapLibre's own controls (the credit
          // and a popup's ✕) are inside the map too, but they are not ours to
          // size: they meet WCAG 2.2's 24 px minimum as shipped, and the credit's
          // links are inline text, which that criterion exempts.
          ours: Boolean(element.getAttribute("data-role")
            || target.closest(".mm-map")),
          third: Boolean(element.closest(".maplibregl-ctrl, .maplibregl-popup")),
          label: (element.getAttribute("aria-label") || element.textContent
            || element.value || "").trim().slice(0, 30),
          w: targetBox.w, h: targetBox.h,
          named: Boolean(element.getAttribute("aria-label")
            || (element.labels && element.labels.length)
            || element.textContent.trim() || element.value),
        });
      }
    }
    const ownText = Array.from(element.childNodes).some(
      (node) => node.nodeType === 3 && node.textContent.trim());
    if (ownText && box.w && box.h) {
      const size = parseFloat(style.fontSize);
      const weight = parseInt(style.fontWeight, 10) || 400;
      const large = size >= 24 || (size >= 18.66 && weight >= 700);
      const front = parse(style.color);
      if (front) {
        contrast.push({
          text: element.textContent.trim().slice(0, 30),
          cls: (element.className || "").toString().slice(0, 28),
          size: size, large: large,
          value: Math.round(ratio(front, element) * 100) / 100,
        });
      }
    }
    if (ownText && element.scrollWidth > element.clientWidth + 1
        && (style.overflowX === "hidden" || style.overflowX === "clip")) {
      clipped.push({
        text: element.textContent.trim().slice(0, 28),
        cls: (element.className || "").toString().slice(0, 28),
        scroll: element.scrollWidth, client: element.clientWidth,
      });
    }
    if (element.matches("input, select, textarea")
        && element.type !== "checkbox" && element.type !== "radio"
        && parseFloat(style.fontSize) < 16) {
      // iOS zooms the whole page for a text field under 16 px.
      smallText.push({ role: element.getAttribute("data-role"),
                       size: parseFloat(style.fontSize) });
    }
  }

  const map = q(".mm-map");
  const sheet = q('[data-role="sheet"]');
  const sheetBox = sheet && !sheet.hidden ? rect(sheet) : null;
  const rail = q(".mm-rail");
  const credit = q(".maplibregl-ctrl-attrib");
  const holder = q(".mm-map__canvas");
  const canvas = q(".maplibregl-canvas");
  const popup = q(".maplibregl-popup-content");
  return {
    viewport: [window.innerWidth, window.innerHeight],
    islands: all.filter((element) => element.classList
      && element.classList.contains("mm-map")).length,
    map: map ? rect(map) : null,
    holder: holder ? [holder.clientWidth, holder.clientHeight] : null,
    canvas: canvas ? [canvas.clientWidth, canvas.clientHeight] : null,
    sheet: sheetBox,
    busy: sheet ? sheet.dataset.busy || null : null,
    mode: sheet ? sheet.dataset.mode : null,
    rail: rail ? rect(rail) : null,
    credit: credit ? rect(credit) : null,
    // The ⓘ is a background-image SVG with no repeat of its own, so any size we
    // give it other than its 24 px intrinsic one tiles it. Reading the two
    // properties that decide that is cheaper than comparing screenshots.
    creditIcon: (() => {
      const button = q(".maplibregl-ctrl-attrib-button");
      if (!button) return null;
      const style = window.getComputedStyle(button);
      return {
        repeat: style.backgroundRepeat,
        size: style.backgroundSize,
        position: style.backgroundPosition,
        box: [button.clientWidth, button.clientHeight],
      };
    })(),
    hud: (() => {
      const element = q(".mm-hud");
      if (!element || element.hidden) return null;
      const box = rect(element);
      return box.h > 0 ? box : null;
    })(),
    // Is the driver on the map at all, and does the driver's dot carry the arrow
    // that keeps it from reading as one more congestion incident?
    me: Boolean(q(".mm-dot--me")),
    meArrow: Boolean(q(".mm-me__arrow")),
    stacked: all.filter((element) => element.dataset && element.dataset.count)
      .length,
    popupFont: popup ? getComputedStyle(popup).fontFamily : null,
    pageScroll: document.documentElement.scrollHeight - window.innerHeight,
    // Where the time went: the page's own milestones, and the mark the island
    // writes when the style has loaded and the first route is drawn. This is a
    // budget *this machine* can measure; a mid-range Android over the tunnel is the
    // only honest answer for the product, and no number here replaces it.
    timing: (() => {
      const navigation = performance.getEntriesByType("navigation")[0];
      const ready = performance.getEntriesByName("mm-ready")[0];
      return {
        domContentLoaded: navigation
          ? Math.round(navigation.domContentLoadedEventEnd)
          : null,
        loadEvent: navigation ? Math.round(navigation.loadEventEnd) : null,
        islandReady: ready ? Math.round(ready.startTime) : null,
      };
    })(),
    controls: controls,
    contrast: contrast,
    clipped: clipped,
    smallText: smallText,
  };
}"""


def audit_state(page, name, check, out):
    """Measure one state, assert the thresholds, and keep the evidence."""
    snap = page.evaluate(SNAPSHOT)
    (out / f"{name}.json").write_text(json.dumps(snap, indent=1), encoding="utf-8")
    page.screenshot(path=str(out / f"{name}.png"))

    print(f"--- {name} ({snap['mode'] or 'no panel'}, viewport {snap['viewport']})")
    print("    timing (ms):", json.dumps(snap["timing"]))
    map_box = snap["map"]
    size = [map_box["w"], map_box["h"]] if map_box else None
    check(f"{name}: the canvas is the size of the map", snap["canvas"], size)
    check(f"{name}: and the container agrees", snap["holder"], size)
    check(f"{name}: one island, not a pile of them", snap["islands"], 1)
    check(f"{name}: the page does not scroll behind the map", snap["pageScroll"], 0)
    check(f"{name}: the panel is not left saying it is busy", snap["busy"], None)
    if name.startswith("01"):
        # The first screen should answer the first question: "Current location" in
        # the field, and the dot it refers to on the map.
        check(f"{name}: the map shows where you are", snap["me"], True)
        check(f"{name}: with the arrow, not a congestion dot", snap["meArrow"], True)

    ours = [row for row in snap["controls"] if row["ours"] and not row["third"]]
    small = [row for row in ours if row["w"] < MIN_TAP or row["h"] < MIN_TAP]
    check(f"{name}: our own controls are at least {MIN_TAP} px", small, [])
    unnamed = [row for row in ours if not row["named"]]
    check(f"{name}: and every one of them has a name", unnamed, [])
    # Reported, not asserted: MapLibre's credit is 24 px and its links are inline
    # text. Worth watching, not ours to change.
    borrowed = [
        f"{row['label']} {row['w']}x{row['h']}"
        for row in snap["controls"]
        if row["third"] and (row["w"] < MIN_TAP or row["h"] < MIN_TAP)
    ]
    if borrowed:
        print(f"    MapLibre's own controls under {MIN_TAP} px: {', '.join(borrowed)}")

    short = [
        row for row in snap["contrast"]
        if row["value"] < MIN_CONTRAST[row["large"]]
    ]
    check(f"{name}: every piece of text meets WCAG AA", short, [])

    clipped = [row for row in snap["clipped"] if row["cls"].startswith("mm-")]
    check(f"{name}: our text is not clipped", clipped, [])
    check(f"{name}: text fields keep 16 px", snap["smallText"], [])

    # The floating chrome has to have given way to the panel: both are pinned to
    # the bottom-right of the same box.
    if snap["sheet"]:
        inside = snap["sheet"]
        check(
            f"{name}: the panel keeps a reading width",
            inside["w"] <= 560,
            True,
        )
        check(
            f"{name}: the map's credit is not under the panel",
            snap["credit"] is None or snap["credit"]["bottom"] <= inside["y"],
            True,
        )
        # A dot in the corner, not a band: MapLibre's compact form arrives expanded
        # unless the island owns the state (ADR 0030).
        check(
            f"{name}: the map's credit is a dot",
            snap["credit"] is None or snap["credit"]["w"] <= 40,
            True,
        )
        # One glyph, not tiles of one. The icon is a 24x24 SVG with no repeat of its
        # own, so shrinking it inside a 22 px dot tiled it: a white disc holding three
        # half "i"s, which is exactly what a phone showed.
        icon = snap["creditIcon"]
        if icon is not None:
            check(
                f"{name}: and its ⓘ is one glyph",
                icon["repeat"] == "no-repeat" and icon["position"].startswith("50%"),
                True,
            )
        # Vertical separation is the design here, so the test is intersection, not
        # one-axis order.
        if snap["credit"] is not None and snap["rail"] is not None:
            credit = snap["credit"]
            rail = snap["rail"]
            overlaps = (
                credit["y"] < rail["bottom"]
                and credit["bottom"] > rail["y"]
                and credit["x"] < rail["right"]
                and credit["right"] > rail["x"]
            )
            check(f"{name}: and it does not sit under the rail", overlaps, False)
        # The guidance column is top-anchored and the panel is bottom-anchored, so a
        # short viewport is where they meet — and the panel paints above the HUD,
        # which would hide the "then" line without anything looking broken.
        if snap["hud"]:
            check(
                f"{name}: the guidance column is not under the panel",
                snap["hud"]["bottom"] <= inside["y"],
                True,
            )
            check(
                f"{name}: the guidance column keeps a reading width",
                snap["hud"]["w"] <= 560,
                True,
            )
    return snap

MIN_CONTRAST = {False: 4.5, True: 3.0}



def run(app, out_dir, executable=None, start=(-26.2041, 28.0473), destination="Durban"):
    """Drive the app through its states and audit each one."""
    from playwright.sync_api import sync_playwright

    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results = []

    def check(label, actual, expected):
        ok = actual == expected
        results.append((ok, label))
        print(("PASS " if ok else "FAIL ") + label)
        if not ok:
            print(f"   expected: {expected!r}")
            print(f"   actual  : {json.dumps(actual)[:600]}")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=executable, args=["--disable-gpu-sandbox"]
        )
        context = browser.new_context(
            viewport={"width": 430, "height": 900},
            device_scale_factor=2,
            is_mobile=True,
            has_touch=True,
        )
        # A phone-shaped plan from a fixed position. The map is the size a driver
        # gets, and the bottom panel is the one that actually ships.
        context.grant_permissions(["geolocation"], origin=app)
        context.set_geolocation({"latitude": start[0], "longitude": start[1]})
        page = context.new_page()
        page.set_default_timeout(120000)
        page.goto(app, wait_until="domcontentloaded")
        page.wait_for_selector('[data-role="plan-to"]')
        page.wait_for_timeout(4000)

        audit_state(page, "01-plan", check, out)
        # The tall-panel landscape case: 900x430 with the plan form open, where the
        # HUD and a 62%-of-height panel have the least room to share.
        page.set_viewport_size({"width": 900, "height": 430})
        page.wait_for_timeout(2500)
        audit_state(page, "02a-landscape-plan", check, out)
        # The other two shapes a phone is not: a car head unit and a tablet held
        # upright. The audit already asserts the things that break at extremes
        # (canvas == map, 44 px targets, contrast, chrome collisions), so the cost
        # of covering them is two viewport sizes.
        for label, size in (
            ("02b-headunit", {"width": 1280, "height": 480}),
            ("02c-tablet", {"width": 768, "height": 1024}),
            ("02d-desktop", {"width": 1440, "height": 900}),
        ):
            page.set_viewport_size(size)
            page.wait_for_timeout(2500)
            audit_state(page, label, check, out)
        page.set_viewport_size({"width": 430, "height": 900})
        page.wait_for_timeout(2000)
        # The vehicle settings live in the plan pane, so they are opened here: by
        # the trip they are hidden and there would be nothing to measure.
        page.click(".mm-plan__more > summary")
        page.wait_for_timeout(1200)
        audit_state(page, "02-vehicle", check, out)
        page.click(".mm-plan__more > summary")
        page.wait_for_timeout(800)

        page.fill('[data-role="plan-to"]', destination)
        page.click('[data-role="plan-go"]')
        page.wait_for_selector('[data-role="sheet"][data-mode="trip"]')
        page.wait_for_timeout(6000)
        audit_state(page, "03-trip", check, out)

        # A closure's stretch, tapped where the island says it is: the state a
        # driver reaches for most.
        points = page.evaluate(
            """() => {
              const find = (root) => {
                const hit = root.querySelector(".mm-map");
                if (hit) return hit;
                for (const element of root.querySelectorAll("*")) {
                  if (element.shadowRoot) {
                    const found = find(element.shadowRoot);
                    if (found) return found;
                  }
                }
                return null;
              };
              const root = find(document);
              const map = root.__mmInstance.map;
              return root.__mmInstance.markers.incidents.slice(0, 4).map(
                (marker) => {
                  const point = map.project(marker.getLngLat());
                  return [Math.round(point.x), Math.round(point.y)];
                });
            }"""
        )
        if points:
            page.mouse.click(points[0][0], points[0][1])
            page.wait_for_timeout(1000)
        else:
            # A quiet feed must not quietly remove a state from the audit: the
            # check count would fall and nothing would say so. Audit it anyway,
            # and say loudly that there was no card to open.
            print(
                "    warning: no incidents on this plan, so the card state is empty"
            )
        audit_state(page, "04-card", check, out)
        if points:
            page.mouse.click(10, 300)  # empty map dismisses
            page.wait_for_timeout(400)

        page.click('[data-role="suggest"]')
        page.wait_for_timeout(800)
        audit_state(page, "05-suggestions", check, out)
        page.click('[data-role="suggest"]')
        page.wait_for_timeout(400)

        page.click('[data-role="start"]')
        page.wait_for_timeout(2500)
        audit_state(page, "06-driving", check, out)
        # Pause mid-drive: the row becomes Resume + Cancel, and the card says so.
        page.click('[data-role="start"]')
        page.wait_for_timeout(900)
        audit_state(page, "06b-paused", check, out)
        page.click('[data-role="start"]')  # resume, so the landscape state is driving
        page.wait_for_timeout(1500)

        # The one layout nobody has looked at: a phone on its side, or a tablet.
        # The panel is capped at 62% of the *height* and the HUD spans the width, so
        # this is exactly where they can be made to eat each other.
        page.set_viewport_size({"width": 900, "height": 430})
        page.wait_for_timeout(2500)
        audit_state(page, "07-landscape", check, out)
        browser.close()

    failed = [row for row in results if not row[0]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    print(f"evidence: {out}/ (a PNG and a JSON snapshot per state)")
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app", default=DEFAULT_APP, help="the running app's URL")
    parser.add_argument("--out", default=DEFAULT_OUT, help="where to keep evidence")
    parser.add_argument(
        "--executable",
        default=None,
        help="browser binary for Playwright (default: its bundled Chromium)",
    )
    parser.add_argument(
        "--start",
        default="-26.2041,28.0473",
        help="lat,lon to plan from (default: Johannesburg)",
    )
    parser.add_argument("--destination", default="Durban")
    args = parser.parse_args(argv)
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("playwright is not installed: pip install playwright")
        return 2
    start = tuple(float(part) for part in args.start.split(","))
    return run(args.app, args.out, args.executable, start, args.destination)


if __name__ == "__main__":
    sys.exit(main())
