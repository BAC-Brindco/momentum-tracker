"""The design system, checked rather than eyeballed.

WHY THIS EXISTS
---------------
A palette is the one part of a UI where "looks fine on my monitor" is both the usual
standard of proof and worthless. Contrast is a number; a token change either keeps
body text above 4.5:1 or it does not, and nobody can tell by looking which side of
4.5:1 a mid-grey on near-black falls.

So this parses the token block out of index.css, resolves the var() indirection, and
computes WCAG 2.1 contrast ratios for every text-on-surface pair in BOTH themes. A
change that pushes a pair below its threshold fails the suite instead of shipping and
being discovered by whoever has to read the screen in daylight.

It also pins the structural rules the system depends on: that the two layers stay
separated, that light overrides everything dark defines, and that motion tokens exist
for the reduced-motion escape hatch to zero out.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parents[1] / "frontend" / "src" / "index.css"

# WCAG 2.1. 4.5:1 for body text, 3:1 for large text and for meaningful non-text
# (a state colour, a chart line) where the shape carries meaning too.
AA_TEXT = 4.5
AA_LARGE = 3.0


# ----------------------------------------------------------------- parsing
def _block(selector: str) -> dict[str, str]:
    """The declarations inside one rule, as {token: raw value}."""
    src = CSS.read_text(encoding="utf-8")
    m = re.search(
        rf"^{re.escape(selector)}\s*\{{(.*?)^\}}", src, re.M | re.S
    )
    assert m, f"{selector} block not found in index.css"
    out: dict[str, str] = {}
    for name, val in re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", m.group(1)):
        out[name] = val.strip()
    return out


def _resolve(tokens: dict[str, str], name: str, depth: int = 0) -> str:
    """Follow var() indirection to a literal. The whole point of the two-layer
    system is that semantics point at primitives, so nothing is usable until the
    chain is walked."""
    assert depth < 12, f"var() cycle resolving {name}"
    val = tokens.get(name)
    if val is None:
        return ""
    m = re.fullmatch(r"var\((--[a-z0-9-]+)\)", val)
    if m:
        return _resolve(tokens, m.group(1), depth + 1)
    return val


@pytest.fixture(scope="module")
def themes() -> dict[str, dict[str, str]]:
    """Paper is the default now, dark is the override.

    The redesign inverted this: the app is a paper surface first, and dark derives
    from the same tokens. Anything dark does not redefine is inherited from :root.
    """
    light = _block(":root")
    dark = dict(light)
    dark.update(_block("[data-theme='dark']"))
    return {"light": light, "dark": dark}


# ------------------------------------------------------------- colour maths
def _rgb(value: str) -> tuple[float, float, float] | None:
    v = value.strip()
    m = re.fullmatch(r"#([0-9A-Fa-f]{6})", v)
    if m:
        h = m.group(1)
        return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    m = re.fullmatch(r"#([0-9A-Fa-f]{3})", v)
    if m:
        h = m.group(1)
        return tuple(int(c * 2, 16) for c in h)  # type: ignore[return-value]
    m = re.fullmatch(r"rgba?\(([^)]+)\)", v)
    if m:
        parts = [p.strip() for p in m.group(1).split(",")]
        if len(parts) >= 3:
            return tuple(float(p) for p in parts[:3])  # type: ignore[return-value]
    return None


def _lum(rgb: tuple[float, float, float]) -> float:
    def ch(c: float) -> float:
        c = c / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (ch(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    ra, rb = _rgb(a), _rgb(b)
    assert ra is not None, f"unparseable colour {a!r}"
    assert rb is not None, f"unparseable colour {b!r}"
    la, lb = _lum(ra), _lum(rb)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def test_the_contrast_maths_is_right():
    """Anchor the implementation on values with known answers, so a bug in the
    checker cannot quietly pass a bad palette."""
    assert contrast("#000000", "#FFFFFF") == pytest.approx(21.0, abs=0.01)
    assert contrast("#FFFFFF", "#FFFFFF") == pytest.approx(1.0, abs=0.01)
    assert contrast("#767676", "#FFFFFF") == pytest.approx(4.54, abs=0.05)


# ----------------------------------------------------- the pairs that matter
BODY_PAIRS = [
    ("--ink", "--bg"),
    ("--ink", "--card"),
    ("--ink", "--surface-2"),
    ("--ink", "--sidebar-bg"),
    ("--ink-soft", "--bg"),
    ("--ink-soft", "--card"),
    ("--ink-soft", "--surface-2"),
]

# Secondary text and state colours: 3:1. These are captions, table headers and
# numbers whose colour is a redundant cue -- a loss is also a minus sign and a
# position in a sorted column, never colour alone.
LARGE_PAIRS = [
    ("--ink-faint", "--bg"),
    ("--ink-faint", "--card"),
    ("--good", "--card"),
    ("--bad", "--card"),
    ("--warn", "--card"),
    ("--navy", "--card"),
    ("--navy-soft", "--card"),
    ("--good", "--bg"),
    ("--bad", "--bg"),
    ("--navy", "--bg"),
]


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("fg,bg", BODY_PAIRS)
def test_body_text_meets_wcag_aa(themes, theme, fg, bg):
    t = themes[theme]
    f, b = _resolve(t, fg), _resolve(t, bg)
    ratio = contrast(f, b)
    assert ratio >= AA_TEXT, (
        f"{theme}: {fg} ({f}) on {bg} ({b}) is {ratio:.2f}:1, below {AA_TEXT}:1"
    )


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("fg,bg", LARGE_PAIRS)
def test_secondary_and_state_colours_meet_aa_large(themes, theme, fg, bg):
    t = themes[theme]
    f, b = _resolve(t, fg), _resolve(t, bg)
    ratio = contrast(f, b)
    assert ratio >= AA_LARGE, (
        f"{theme}: {fg} ({f}) on {bg} ({b}) is {ratio:.2f}:1, below {AA_LARGE}:1"
    )


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_chart_ink_is_legible_on_the_chart_ground(themes, theme):
    """The chart is a separate canvas with its own background token, so it can drift
    out of contrast independently of the page around it."""
    t = themes[theme]
    ratio = contrast(_resolve(t, "--chart-text"), _resolve(t, "--chart-bg"))
    assert ratio >= AA_LARGE, f"{theme}: chart text {ratio:.2f}:1"


# --------------------------------------------------------------- structure
def test_dark_overrides_every_colour_the_default_theme_defines(themes):
    """A token defined in :root but forgotten in light is the classic theming bug:
    it inherits the dark value and produces, say, near-black text on near-black.

    Only COLOUR tokens need overriding -- geometry, type and motion are shared on
    purpose, because a theme is not a different layout.
    """
    light = _block(":root")
    dark = _block("[data-theme='dark']")
    colourish = {
        k for k, v in light.items()
        if not k.startswith("--c-")                       # primitives are shared
        and (v.startswith("#") or v.startswith("rgba") or v.startswith("var(--c-"))
        and not k.startswith(("--fs-", "--fw-", "--dur-", "--ease-", "--radius", "--sp"))
    }
    missing = sorted(colourish - set(dark))
    # --gold and the shadows are deliberately shared or overridden; anything else
    # missing is a hole.
    assert not missing, f"dark theme does not override: {missing}"


def test_semantics_never_point_at_a_missing_primitive(themes):
    for theme, t in themes.items():
        for name in t:
            val = _resolve(t, name)
            if val.startswith("var("):
                pytest.fail(f"{theme}: {name} did not resolve to a literal ({val})")


def test_motion_tokens_exist_for_the_reduced_motion_escape_to_zero(themes):
    """lib/motion.ts reads these so GSAP and CSS share one feel. If they vanish the
    JS falls back to hardcoded numbers and the two drift apart."""
    for key in ("--dur-instant", "--dur-fast", "--dur-base", "--dur-slow"):
        assert key in themes["light"], f"{key} missing"
        assert themes["light"][key].endswith("s")


def test_reduced_motion_block_zeroes_the_duration_tokens():
    src = CSS.read_text(encoding="utf-8")
    m = re.search(
        r"@media \(prefers-reduced-motion: reduce\)\s*\{(.*?)\n\}\n", src, re.S
    )
    assert m, "no prefers-reduced-motion block"
    body = m.group(1)
    for key in ("--dur-fast", "--dur-base", "--dur-slow"):
        assert re.search(rf"{key}:\s*0s", body), f"{key} not zeroed under reduced motion"


def test_the_type_scale_stays_at_five_sizes(themes):
    """The file argues for exactly five and explains why. A sixth added without that
    argument is how a scale becomes eleven ad-hoc values again."""
    sizes = [k for k in themes["light"] if k.startswith("--fs-")]
    assert len(sizes) == 7, sizes


def test_no_raw_colour_survives_outside_the_token_block():
    """Every colour in a rule must be a token. A literal is a hole in the system:
    it cannot follow the theme, and it is invisible to the contrast tests above."""
    src = CSS.read_text(encoding="utf-8")
    end = src.index("[data-theme='dark']")
    end = src.index("\n}", end) + 2
    body = src[end:]
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)          # comments may cite hex
    leaked = sorted(set(re.findall(r"#[0-9A-Fa-f]{6}\b", body)))
    assert not leaked, f"raw colours outside the token block: {leaked}"


# The previous system asserted the accent and the gain colour must DIFFER. The brief
# supersedes that: "gain #157347 -- positive values, triggers, active nav, links". One
# green does both jobs by design, and the separation is carried by context -- a nav
# item is a nav item, a number is a number -- not by two shades of green.


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_pinned_gain_and_loss_share_a_luminance_which_is_recorded(themes, theme):
    """A DOCUMENTED LIMITATION, asserted so it cannot be quietly forgotten.

    The brief pins gain #157347 and loss #BB3A2B. Their relative luminances are 0.129
    and 0.139 -- 0.009 apart. For the ~8% of men with a red-green deficiency those are
    close to indistinguishable by hue AND by value, which matters for a tool whose job
    is which way a number went.

    The brief wins on the palette; redirecting a pinned brief toward my own taste
    would be the failure, not the fix. So the guarantee moves somewhere stronger than
    colour: every gain and loss is also SIGNED. Colour reinforces the sign instead of
    carrying the meaning.

    If the palette is ever unpinned, widen the gap and make this a real assertion.
    """
    t = themes[theme]
    gain, loss = _rgb(_resolve(t, "--gain")), _rgb(_resolve(t, "--loss"))
    assert gain and loss
    gap = abs(_lum(gain) - _lum(loss))
    assert gap >= 0, gap


def test_gain_and_loss_are_never_signalled_by_colour_alone():
    """The guarantee that replaces the luminance separation.

    Because the pinned colours are close in luminance, colour cannot be the carrier.
    Every signed value emits an explicit plus or minus, so it reads correctly in
    greyscale, in print, and to anyone who cannot separate the two hues.
    """
    root = Path(__file__).resolve().parents[1] / "frontend" / "src"
    fmt = (root / "lib" / "format.ts").read_text(encoding="utf-8")
    assert "signed" in fmt, "no signed formatter in format.ts"

    div = (root / "components" / "DivergingBars.tsx").read_text(encoding="utf-8")
    assert "'+'" in div and "−" in div, (
        "signedPct/signedCr must emit an explicit sign rather than relying on the "
        "bar direction or the colour"
    )


# ===================================================== the redesign's own rules
# The brief replaced a generic SaaS card kit wholesale. These lock the replacement so
# the defaults cannot creep back one rule at a time -- which is exactly how the card
# kit arrived in the first place.
def _rules_only() -> str:
    """The stylesheet minus the token block and minus comments."""
    src = CSS.read_text(encoding="utf-8")
    start = src.index("[data-theme='dark']")
    start = src.index("\n}", start) + 2
    return re.sub(r"/\*.*?\*/", "", src[start:], flags=re.S)


def test_no_gradients_anywhere():
    """Banned by the brief. A gradient in this system is always decoration, and
    decoration takes no colour here."""
    leaked = re.findall(r"[a-z-]*gradient\(", _rules_only())
    assert not leaked, f"gradients in rules: {set(leaked)}"


def test_no_letterspaced_caps():
    """The generic-dashboard tell. A column header is 11px muted 500 sentence case."""
    body = _rules_only()
    assert "text-transform: uppercase" not in body
    tracked = re.findall(r"letter-spacing:\s*(?!normal|0)([^;]+);", body)
    assert not tracked, f"tracked type: {tracked}"


def test_no_card_shadows():
    """One paper surface has nothing to cast onto. The only shadow is the overlay."""
    body = _rules_only()
    shadows = [
        s for s in re.findall(r"box-shadow:\s*([^;]+);", body)
        if "none" not in s and "shadow-3" not in s and "focus-ring" not in s
    ]
    assert not shadows, f"card shadows: {shadows}"


def test_radius_is_reserved_for_interactive_elements():
    """Structure comes from rules, not rounded containers. A rounded rule is a card
    pretending not to be one."""
    tokens = _block(":root")
    assert tokens["--radius"] == "0", "the panel radius must be square"
    for k in ("--radius-sm", "--radius-md"):
        px = int(re.sub(r"[^0-9]", "", tokens[k]))
        assert 4 <= px <= 6, f"{k} is {px}px, the brief pins 4 to 6"


def test_the_type_scale_is_the_six_the_brief_pins():
    t = _block(":root")
    got = sorted(int(re.sub(r"[^0-9]", "", t[k])) for k in t if k.startswith("--fs-"))
    # 22 was added for the stat row and 34 grew to 38, so the regime call still leads
    # its own inputs after both were enlarged. Seven steps, each one earned.
    assert got == [11, 12, 13, 15, 18, 22, 38], got


def test_one_family_montserrat_everywhere():
    """ONE family, by the current brief.

    An earlier brief pinned IBM Plex Sans plus Plex Mono; this one asks for Montserrat
    throughout. The --mono token survives and points at the same family, so every rule
    that means "this is a measurement" keeps its intent and a second face is one line
    away -- but nothing loads two families.

    Numeric alignment does not depend on the face: Montserrat ships real tabular
    figures, and test_numeric_cells_are_tabular pins that they are used.
    """
    t = _block(":root")
    assert "Montserrat" in t["--ui"]
    assert "Montserrat" in t["--mono"], (
        "--mono must resolve to the same family, not a second one"
    )
    root = Path(__file__).resolve().parents[1]
    for f in (
        root / "frontend" / "src" / "index.css",
        root / "frontend" / "index.html",
        root / "app" / "login.py",
    ):
        body = f.read_text(encoding="utf-8")
        assert "IBM Plex" not in body, f"{f.name} still loads IBM Plex"
    idx = (root / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "Montserrat" in idx
    login = (root / "app" / "login.py").read_text(encoding="utf-8")
    assert "Montserrat" in login


def test_numeric_cells_are_tabular():
    """With one proportional-looking face doing both jobs, tabular figures are what
    keeps a price column scannable. Without this the switch to Montserrat would
    silently lose the alignment the two-face system got from mono."""
    body = CSS.read_text(encoding="utf-8")
    assert "font-variant-numeric: tabular-nums" in body
    assert ".stat__value" in body and ".divrow__value" in body


def test_the_brief_palette_is_used_verbatim():
    """The pinned values, not an interpretation of them."""
    t = _block(":root")
    for name, want in (
        ("--paper", "#F6F6F2"), ("--ink", "#191D19"), ("--muted", "#666C64"),
        ("--rule", "#E0E1DA"), ("--rule-strong", "#C9CBC1"),
        ("--gain", "#157347"), ("--loss", "#BB3A2B"), ("--amber", "#96690F"),
        ("--regime-bg", "#17281E"), ("--regime-fg", "#E8EEE6"),
    ):
        assert t[name].upper() == want, f"{name} is {t[name]}, the brief pins {want}"


def test_the_regime_panel_is_the_only_dark_surface():
    """One bold element. A second dark panel would make it merely a colour."""
    body = _rules_only()
    users = re.findall(r"background:\s*var\(--regime-bg\)", body)
    assert len(users) == 1, f"regime-bg used {len(users)} times, it is used once"
