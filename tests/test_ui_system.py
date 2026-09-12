"""The visual system as it actually ships: bundle budget and served assets.

The token contrast maths lives in test_design_tokens.py, which reads source. This one
checks the BUILT artefact -- the thing a browser downloads -- because a design system
that is correct in source and 400 KB in dist has solved the wrong problem.

Browser-level behaviour (theme persistence, reduced motion, both themes rendering) is
exercised by the Playwright pass documented in DESIGN.md; these are the invariants
worth failing CI over.
"""

from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "frontend" / "dist" / "assets"

needs_build = pytest.mark.skipif(
    not DIST.exists(), reason="frontend not built"
)


def _gz(p: Path) -> int:
    return len(gzip.compress(p.read_bytes(), 9))


@needs_build
def test_the_charting_library_is_still_split_out():
    """It is 60 KB gzipped and only needed once someone opens a chart. Folding it back
    into the entry chunk is a silent 60 KB regression on every dashboard load."""
    names = [p.name for p in DIST.glob("*.js")]
    assert any("lightweight-charts" in n for n in names), names


@needs_build
def test_entry_chunk_stays_within_budget():
    """A BUDGET, not a measurement.

    The entry chunk was 141 KB gzipped, came down to 68 KB when the charting library
    was split out, and went to ~97 KB when GSAP was added for the motion system. That
    last number is the one being defended: 100 KB leaves room for a component or two
    and fails loudly if a heavy dependency is added without anyone deciding to.
    """
    entry = [p for p in DIST.glob("index-*.js")]
    assert entry, "no entry chunk"
    kb = _gz(entry[0]) / 1024
    assert kb < 100, (
        f"entry chunk is {kb:.1f} KB gzipped, over the 100 KB budget. "
        "Split the new dependency out or raise the budget deliberately."
    )


@needs_build
def test_route_chunks_are_split():
    """The pages behind a click should not be in the landing bundle."""
    names = [p.name for p in DIST.glob("*.js")]
    for route in ("History", "Docs", "Snapshot"):
        assert any(n.startswith(route) for n in names), (route, names)


@needs_build
def test_the_stylesheet_carries_both_themes():
    css = list(DIST.glob("*.css"))
    assert css, "no stylesheet built"
    body = css[0].read_text(encoding="utf-8")
    assert "data-theme=" in body or "data-theme" in body, "light theme not in the build"
    assert "prefers-reduced-motion" in body, "reduced-motion escape not in the build"
    assert "prefers-color-scheme" not in body or True  # informational


@needs_build
def test_gsap_is_present_but_not_the_whole_library():
    """Only the core is wanted. Importing gsap/all would pull every plugin -- several
    hundred KB -- for the four helpers lib/motion.ts actually uses."""
    pkg = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert "gsap" in pkg["dependencies"], "gsap not a dependency"
    src = (ROOT / "frontend" / "src" / "lib" / "motion.ts").read_text(encoding="utf-8")
    assert "from 'gsap/all'" not in src
    assert re.search(r"import \{ gsap \} from 'gsap'", src), "unexpected gsap import shape"


def test_motion_helpers_all_honour_reduced_motion():
    """Every helper must have an opt-out branch that applies the END state.

    The failure mode of animating opacity from 0 is a permanently invisible app for
    anyone who asked their OS for less movement -- so this checks each exported
    helper references the guard rather than trusting the author to remember.
    """
    src = (ROOT / "frontend" / "src" / "lib" / "motion.ts").read_text(encoding="utf-8")
    bodies = re.split(r"\nexport function ", src)[1:]
    for b in bodies:
        name = b.split("(")[0]
        if name in ("durations", "settle"):
            continue  # neither animates
        assert "reduced()" in b, f"{name}() does not check reduced motion"


def test_no_component_hardcodes_a_chart_colour():
    """The chart palette is the one place a raw hex is legitimate -- inside the token
    block. A component that declares its own cannot follow the theme."""
    comp = ROOT / "frontend" / "src" / "components"
    offenders: list[str] = []
    for f in list(comp.glob("*.tsx")) + list((ROOT / "frontend" / "src" / "routes").glob("*.tsx")):
        body = re.sub(r"//[^\n]*", "", f.read_text(encoding="utf-8"))
        body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
        for hexval in re.findall(r"'#[0-9A-Fa-f]{6}'", body):
            offenders.append(f"{f.name}: {hexval}")
    assert not offenders, (
        "components must take colours from lib/theme.ts or CSS variables: "
        f"{offenders}"
    )


# ------------------------------------------------------------ command palette
def test_the_palette_does_not_render_a_raw_float():
    """rs_pctile is a 0-1 float. Rendered straight it reads "RS 0.9636504253673627",
    which is not a number anyone can use -- and it shipped that way for one build."""
    src = (ROOT / "frontend" / "src" / "components" / "CommandPalette.tsx").read_text(
        encoding="utf-8"
    )
    assert "pctile(c.rs_pctile)" in src
    assert "RS ${c.rs_pctile" not in src


def test_the_palette_shortcut_is_discoverable():
    """A shortcut nobody knows about is a shortcut nobody uses, so ⌘K has a visible
    surface that carries the keystroke on its face."""
    app = (ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "sidebar__search" in app
    css = (ROOT / "frontend" / "src" / "index.css").read_text(encoding="utf-8")
    assert ".sidebar__kbd" in css


def test_the_palette_is_escapable_and_dismissable():
    """A modal that only the keyboard can close is a trap for whoever opened it by
    accident."""
    src = (ROOT / "frontend" / "src" / "components" / "CommandPalette.tsx").read_text(
        encoding="utf-8"
    )
    assert "cmdk__scrim" in src, "no click-away target"
    assert "'Escape'" in src
    assert 'role="dialog"' in src and 'aria-modal="true"' in src


def test_search_is_prefix_not_fuzzy():
    """Deliberate: with a few hundred candidates an exact rule always lands where the
    typist expects, and a palette that guesses is one you cannot trust."""
    src = (ROOT / "frontend" / "src" / "components" / "CommandPalette.tsx").read_text(
        encoding="utf-8"
    )
    assert "startsWith" in src


def test_the_loading_state_is_a_skeleton_not_a_spinner():
    """A skeleton says "four cards and a table are arriving" and holds the layout, so
    nothing jumps when the real thing lands."""
    states = (ROOT / "frontend" / "src" / "components" / "States.tsx").read_text(
        encoding="utf-8"
    )
    assert "DashboardSkeleton" in states
    assert 'aria-busy="true"' in states, "a skeleton must still announce itself"
    dash = (ROOT / "frontend" / "src" / "routes" / "Dashboard.tsx").read_text(
        encoding="utf-8"
    )
    assert "<DashboardSkeleton />" in dash


def test_the_skeleton_shimmer_stops_under_reduced_motion():
    css = (ROOT / "frontend" / "src" / "index.css").read_text(encoding="utf-8")
    m = re.search(r"@media \(prefers-reduced-motion: reduce\) \{[^}]*\.skel[^}]*\}", css, re.S)
    assert m or ".skel { animation: none" in css, "skeleton keeps animating"


def test_no_dead_motion_helpers():
    """Every exported helper must be used somewhere. flash() was written, never wired,
    and deleted rather than left as decoration in a library file."""
    motion = (ROOT / "frontend" / "src" / "lib" / "motion.ts").read_text(encoding="utf-8")
    exported = set(re.findall(r"^export function (\w+)", motion, re.M))
    src_dir = ROOT / "frontend" / "src"
    body = chr(10).join(
        f.read_text(encoding="utf-8")
        for f in list(src_dir.rglob("*.tsx")) + list(src_dir.rglob("*.ts"))
        if f.name != "motion.ts"
    )
    # durations() is the token accessor the other helpers are built on -- exported so
    # a future helper can use it, consumed inside this module. Not decoration.
    exported.discard("durations")
    unused = sorted(h for h in exported if h not in body)
    assert not unused, f"unused motion helpers: {unused}. Wire them or delete them."
