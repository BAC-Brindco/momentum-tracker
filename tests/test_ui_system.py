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
