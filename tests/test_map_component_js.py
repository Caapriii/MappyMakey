"""The island's JavaScript: one module at runtime, two files on disk.

The maths half is unit-tested in `ui/tests` with `node --test`; these tests pin
the plumbing that makes that possible, and guard against a moved function being
left behind (a duplicate definition would shadow the tested one silently).
"""

from pathlib import Path

import importlib.util
import re
import sys

import map_view

UI_DIR = Path(map_view.__file__).resolve().parent / "ui"

DECLARATION = re.compile(
    r"^(?:const|let|function|class)\s+([A-Za-z_$][\w$]*)"
)

MATH_FUNCTIONS = (
    "toRadians",
    "haversineKm",
    "nearestIndex",
    "currentStepIndex",
    "nextTurn",
    "turnSentence",
    "turnSpeech",
    "turnGlyph",
    "thenLine",
    "segmentDistanceKm",
    "distanceToRouteKm",
    "trackIndex",
    "routeSignature",
    "distanceAheadKm",
    "distanceBetweenKm",
    "formatDuration",
    "formatDistance",
    "spokenDistance",
    "arrivalClock",
    "cumulativeKm",
    "incidentLineCollection",
)


def test_the_component_carries_both_halves_in_one_module():
    js = map_view.component_js()

    # Maths first: the component calls it, and function declarations hoist only
    # within a module, so order is what keeps one scope working.
    assert js.index("export function haversineKm") < js.index(
        "export default function (component)"
    )
    assert "<div class=\"mm-map\">" in map_view._MAP_HTML


def test_no_top_level_name_is_declared_twice_across_the_island():
    """One module scope, five files: a repeated name silently shadows the other.

    The island is concatenated, so this is the failure mode the split invites —
    and it is invisible to Python, because the browser simply throws a SyntaxError
    and the map never appears.
    """
    seen = {}
    duplicates = []
    for name in map_view.ISLAND_JS:
        text = (UI_DIR / name).read_text(encoding="utf-8")
        for line in text.splitlines():
            match = DECLARATION.match(line)
            if not match:
                continue
            declared = match.group(1).split(",")[0].strip()
            if declared in seen:
                duplicates.append(f"{declared} in {seen[declared]} and {name}")
            else:
                seen[declared] = name
    assert duplicates == [], f"top-level names declared twice: {duplicates}"


def test_every_island_file_is_composed_exactly_once():
    js = map_view.component_js()

    for name in map_view.ISLAND_JS:
        assert (UI_DIR / name).exists(), f"{name} is composed but missing"
    # The bundle is the files, in order, and nothing else.
    expected = "\n".join(
        (UI_DIR / name).read_text(encoding="utf-8") for name in map_view.ISLAND_JS
    )
    assert js == expected


def test_the_maths_is_not_also_defined_in_the_component():
    others = {
        name: (UI_DIR / name).read_text(encoding="utf-8")
        for name in map_view.ISLAND_JS
        if name != "map_math.js"
    }

    for name in MATH_FUNCTIONS:
        for filename, text in others.items():
            assert f"function {name}(" not in text, f"{name} is defined twice ({filename})"


def test_every_maths_function_is_exported_for_the_node_tests():
    maths = (UI_DIR / "map_math.js").read_text(encoding="utf-8")

    for name in MATH_FUNCTIONS:
        assert f"export function {name}(" in maths, f"{name} is not exported"


def test_no_top_level_name_is_declared_twice_in_the_bundle():
    """The two files share one module scope at runtime.

    A duplicate `const` / `function` there is a SyntaxError that kills the whole
    island — no map, no guidance, no error a Python test would see. This caught a
    turn-glyph table colliding with the basemap's font endpoint.
    """
    js = map_view.component_js()

    declared = {}
    for match in re.finditer(
        r"^(?:export\s+)?(?:const|let|var|function|class)\s+([A-Za-z_$][\w$]*)",
        js,
        re.MULTILINE,
    ):
        name = match.group(1)
        declared.setdefault(name, []).append(match.start())

    duplicates = {name: hits for name, hits in declared.items() if len(hits) > 1}
    assert duplicates == {}, f"declared more than once: {sorted(duplicates)}"


def test_the_stylesheet_is_tokens_then_rules():
    css = map_view.component_css()

    # tokens.css also declares `.mm-map`, so compare against a rule that only the
    # component stylesheet has.
    assert css.index("--mm-surface") < css.index(".mm-nav {")
    # Safe areas are what stop the controls sitting under a home indicator.
    assert "env(safe-area-inset-bottom" in css
    assert "var(--mm-safe-bottom)" in css


def test_the_component_stylesheet_paints_no_raw_colours():
    """Every colour resolves through tokens.css, so the palette is one file."""
    component = (UI_DIR / "map_component.css").read_text(encoding="utf-8")

    for literal in ("#34a853", "#10161f", "#c62828", "rgba(12, 18, 26", "#ff9800"):
        assert literal not in component, f"{literal} should be a token"


def test_the_node_harness_declares_itself_a_module():
    """Without this, node reads ui/*.js as CommonJS and rejects `export`."""
    package = (UI_DIR / "package.json").read_text(encoding="utf-8")

    assert '"type": "module"' in package
    assert (UI_DIR / "tests" / "map_math.test.mjs").exists()


def _nav_harness():
    """Load tools/nav_harness.py by path: tools/ is not an installed package."""
    path = UI_DIR.parent / "tools" / "nav_harness.py"
    spec = importlib.util.spec_from_file_location("nav_harness", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["nav_harness"] = module
    spec.loader.exec_module(module)
    return module


def test_the_navigation_harness_mounts_the_real_component(tmp_path):
    """The browser harness is only worth anything if it is the shipped island."""
    harness = _nav_harness()

    target = harness.build(tmp_path)
    page = (target / "index.html").read_text(encoding="utf-8")
    bundle = (target / "bundle.mjs").read_text(encoding="utf-8")

    # It must serve exactly what Streamlit serves, not a copy that can drift.
    assert bundle == map_view.component_js()
    assert "<div class=\"mm-map\">" in page
    # In a shadow root, as Streamlit mounts a component. A harness in the light DOM
    # passes checks the app fails — it hid a popover that closed on its own opening,
    # because a click inside a shadow root reaches `document` retargeted to its host.
    assert "attachShadow" in page
    # A harness on a machine with no GPS has to supply both devices itself.
    assert "watchPosition" in page and "window.__fix" in page
    # ...including the one-shot fix the start field asks for as the panel opens.
    # Without it the island throws on mount and every check fails at once.
    assert "getCurrentPosition" in page and "window.__geoRequests" in page
    assert "speechSynthesis" in page and "window.__spoken" in page


def test_the_navigation_harness_has_every_element_the_island_queries(tmp_path):
    """A missing data-role is a silently dead control, and only a browser sees it."""
    harness = _nav_harness()
    page = (harness.build(tmp_path) / "index.html").read_text(encoding="utf-8")
    component = (UI_DIR / "map_component.js").read_text(encoding="utf-8")

    roles = set(re.findall(r'\[data-role="([a-z-]+)"\]', component))
    assert roles, "the component queries no roles at all"

    for role in sorted(roles):
        assert f'data-role="{role}"' in page, f"{role} is queried but not mounted"
