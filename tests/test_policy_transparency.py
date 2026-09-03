"""The honesty pass: disclaimer, regime policy, benchmark proxy, squeeze rename.

The load-bearing test in this file is
`test_default_policy_reproduces_the_shipped_regime_exactly` -- everything else in the
pass was meant to be additive, and that test is what proves it.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import polars as pl
import pytest

from app.config import PROJECT_ROOT, Settings
from momentum import regime as R
from momentum.signals import registry, squeeze

# The exact inputs the app was built against, from the live 2026-09-01 scan.
LIVE_INDEX_VS = -0.021700876405644998
LIVE_INDEX_RISING = False
LIVE_BREADTH = 60.55257099002302
LIVE_REASON = "index below 200DMA but breadth 61%"


def S(**over) -> Settings:
    return Settings(**over)


# ================================================ 1. the disclaimer (REMOVED)
# The persistent "Signals, not recommendations" banner and its API meta field were
# removed at the owner's request on 2026-09-03. The five tests that pinned it are
# gone with it -- a test asserting a deleted feature is noise, not coverage.
#
# The substantive fact it stated has not been deleted, only relocated: the in-app
# guide (/guide) states under "What it does not do" that no backtest exists for any
# cell. test_guide_states_the_no_backtest_fact below pins that, so the claim cannot
# quietly disappear from the documentation too.
def test_guide_states_the_no_backtest_fact():
    src = (PROJECT_ROOT / "frontend" / "src" / "routes" / "Docs.tsx").read_text(
        encoding="utf-8"
    )
    low = src.lower()
    assert "no backtest exists" in low
    assert "walk-forward" in low or "out-of-sample" in low
    assert "makes no claim that" in low


def test_the_banner_and_its_api_field_are_gone():
    cfg = (PROJECT_ROOT / "app" / "config.py").read_text(encoding="utf-8")
    routes = (PROJECT_ROOT / "app" / "api" / "routes.py").read_text(encoding="utf-8")
    assert "DISCLAIMER" not in cfg
    assert "DISCLAIMER" not in routes
    assert not (PROJECT_ROOT / "frontend" / "src" / "components" / "Disclaimer.tsx").exists()
    assert not (PROJECT_ROOT / "frontend" / "src" / "lib" / "disclaimer.ts").exists()


# ====================================================== 2. regime policy layer
def test_default_policy_is_min():
    assert S().regime_policy == "min"


def test_default_policy_reproduces_the_shipped_regime_exactly():
    """THE regression guard for this whole pass.

    State, multiplier AND the reason string must be byte-identical to what the app
    produced before the policy layer existed, on the real inputs from 2026-09-01.
    """
    state, reason = R._map_state(
        LIVE_INDEX_VS, LIVE_INDEX_RISING, LIVE_BREADTH, False, "unavailable", "min"
    )
    assert state == "neutral"
    assert R.RISK_MULTIPLIER[state] == 0.5
    assert reason == LIVE_REASON


def test_min_is_unanimity_across_all_nine_input_combinations():
    """Pins the truth table: an extreme requires BOTH legs to agree.

    Encoded as (index_vs, rising, breadth) -> expected state.
    """
    cases = [
        # trend risk_on
        (0.05, True, 60.0, "risk_on"),    # on  + on  -> on
        (0.05, True, 45.0, "neutral"),    # on  + mid -> neutral
        (0.05, True, 30.0, "neutral"),    # on  + off -> neutral
        # trend neutral (above but not rising)
        (0.05, False, 60.0, "neutral"),
        (0.05, False, 45.0, "neutral"),
        (0.05, False, 30.0, "neutral"),
        # trend risk_off (at or below)
        (-0.02, False, 60.0, "neutral"),  # off + on  -> neutral  <- today
        (-0.02, False, 45.0, "neutral"),  # off + mid -> neutral
        (-0.02, False, 30.0, "risk_off"), # off + off -> off
    ]
    for index_vs, rising, breadth, expected in cases:
        state, _ = R._map_state(index_vs, rising, breadth, False, "unavailable", "min")
        assert state == expected, (
            f"index_vs={index_vs} rising={rising} breadth={breadth}: "
            f"expected {expected}, got {state}"
        )


def test_veto_is_elementwise_min_and_differs_from_the_default_today():
    """The documented divergence, asserted rather than left as a claim.

    On today's inputs the default halves the book and veto stands it down entirely.
    This is why the two are separate policies and not two readings of one.
    """
    veto_state, veto_reason = R._map_state(
        LIVE_INDEX_VS, LIVE_INDEX_RISING, LIVE_BREADTH, False, "unavailable", "veto"
    )
    min_state, _ = R._map_state(
        LIVE_INDEX_VS, LIVE_INDEX_RISING, LIVE_BREADTH, False, "unavailable", "min"
    )
    assert veto_state == "risk_off"
    assert R.RISK_MULTIPLIER[veto_state] == 0.0
    assert min_state == "neutral"
    assert veto_state != min_state
    assert "weakest leg wins" in veto_reason


def test_veto_takes_the_weakest_leg_in_every_direction():
    for index_vs, rising, breadth, expected in [
        (0.05, True, 60.0, "risk_on"),     # both on
        (0.05, True, 45.0, "neutral"),     # on + mid -> mid
        (0.05, True, 30.0, "risk_off"),    # on + off -> off
        (-0.02, False, 60.0, "risk_off"),  # off + on -> off
    ]:
        state, _ = R._map_state(index_vs, rising, breadth, False, "unavailable", "veto")
        assert state == expected, f"veto({index_vs},{breadth}) -> {state} != {expected}"


def test_blend_averages_the_legs():
    # risk_off(0.0) + risk_on(1.0) -> 0.5 -> neutral
    state, reason = R._map_state(
        LIVE_INDEX_VS, LIVE_INDEX_RISING, LIVE_BREADTH, False, "unavailable", "blend"
    )
    assert state == "neutral"
    assert "score 0.50" in reason
    # both legs on -> 1.0 -> risk_on
    assert R._map_state(0.05, True, 60.0, False, "unavailable", "blend")[0] == "risk_on"
    # both legs off -> 0.0 -> risk_off
    assert R._map_state(-0.02, False, 30.0, False, "unavailable", "blend")[0] == "risk_off"


def test_blend_declares_its_bands_unvalidated():
    """The 0.25/0.75 cut-offs are round numbers, not fitted -- the UI must not imply
    otherwise."""
    _, reason = R._map_state(0.05, True, 45.0, False, "unavailable", "blend")
    assert "unvalidated" in reason


def test_every_policy_collapses_to_neutral_on_missing_inputs():
    for pol in R.POLICIES:
        for args in ((None, None, 60.0), (0.05, True, None)):
            state, reason = R._map_state(*args, False, "unavailable", pol)
            assert state == "neutral", f"{pol} did not default to neutral"
            assert "unavailable" in reason


def test_unknown_policy_raises_rather_than_silently_using_the_default():
    """Running "min" when the operator asked for "veto" would misreport the sizing."""
    with pytest.raises(ValueError, match="unknown regime_policy"):
        R._map_state(0.05, True, 60.0, False, "unavailable", "whatever")


def test_all_three_policies_are_selectable_from_config():
    assert set(R.POLICIES) == {"min", "blend", "veto"}
    for pol in R.POLICIES:
        assert S(regime_policy=pol).regime_policy == pol


# --------------------------------------------------------------- mixed / legibility
def test_mixed_is_true_when_the_legs_disagree():
    t = R.verdict_trend(LIVE_INDEX_VS, LIVE_INDEX_RISING)
    b = R.verdict_breadth(LIVE_BREADTH)
    assert (t, b) == ("risk_off", "risk_on")
    assert R.inputs_disagree(t, b) is True


def test_mixed_distinguishes_disagreement_from_both_middling():
    """Both neutral produces the same state but is NOT a mixed reading."""
    t = R.verdict_trend(0.03, False)      # above, not rising -> neutral
    b = R.verdict_breadth(45.0)           # 40..50            -> neutral
    assert (t, b) == ("neutral", "neutral")
    assert R.inputs_disagree(t, b) is False


def test_mixed_is_false_when_a_leg_is_unmeasurable():
    assert R.inputs_disagree(None, "risk_on") is False
    assert R.inputs_disagree("risk_on", None) is False


def _regime_on_live_inputs(**over) -> R.Regime:
    """Build a Regime from a benchmark frame engineered to hit the live inputs."""
    n = 300
    # Falling 200DMA with price below it.
    closes = [300.0 - i * 0.4 for i in range(n)]
    d0 = dt.date(2026, 9, 1) - dt.timedelta(days=n - 1)
    bench = pl.DataFrame(
        {
            "trade_date": [d0 + dt.timedelta(days=i) for i in range(n)],
            "close": closes,
        }
    )
    frames = {}
    for i in range(61):
        frames[f"UP{i}"] = pl.DataFrame({"close": [110.0], "sma200": [100.0]})
    for i in range(39):
        frames[f"DN{i}"] = pl.DataFrame({"close": [90.0], "sma200": [100.0]})
    return R.evaluate(dt.date(2026, 9, 1), bench, frames, S(**over))


def test_regime_exposes_the_raw_inputs_and_the_verdicts():
    rg = _regime_on_live_inputs()
    j = rg.to_api()
    for k in ("index_vs_200dma", "breadth_pct", "trend_verdict", "breadth_verdict",
              "mixed", "policy", "policy_options"):
        assert k in j, f"/api/regime is missing {k}"
    assert j["mixed"] is True
    assert j["state"] == "neutral"


def test_switching_policy_changes_the_state_on_a_mixed_tape():
    assert _regime_on_live_inputs(regime_policy="min").state == "neutral"
    assert _regime_on_live_inputs(regime_policy="veto").state == "risk_off"


# ================================================== 3. benchmark proxy honesty
def test_benchmark_is_no_longer_a_proxy():
    """RESOLVED 2026-09-03: the real Nifty 50 level is ingested, so the flag is false."""
    s = S()
    assert s.benchmark_is_proxy is False
    assert s.benchmark == "NIFTY 50"
    assert s.benchmark_table == "silver.index_daily"


def test_proxy_caveat_still_names_the_correlated_error_when_a_proxy_is_used():
    """The reason a proxy matters is not tracking error in general -- it is that the
    error is largest at the decision boundary.

    The default benchmark is the real index now, so this exercises the path that
    still applies: pointing BENCHMARK back at a tradeable symbol must re-raise the
    caveat with its reasoning intact.
    """
    proxied = S(
        benchmark="NIFTYBEES", benchmark_table=None, benchmark_index_key=None,
        benchmark_is_proxy=True,
    )
    text = R.benchmark_caveat(proxied)
    assert text is not None
    low = text.lower()
    assert "proxy" in low
    assert "risk-off" in low or "risk off" in low
    assert "real index" in low


def test_caveat_disappears_when_a_real_index_is_configured():
    """The zero-code swap: set the flag false and the caveat is gone."""
    assert R.benchmark_caveat(S(benchmark_is_proxy=False)) is None
    rg = _regime_on_live_inputs(benchmark_is_proxy=False)
    assert rg.benchmark_is_proxy is False
    assert rg.to_api()["benchmark_caveat"] is None


def test_regime_carries_the_proxy_flag_to_the_api_in_both_states():
    """The field must always be present, so a consumer can rely on reading it."""
    real = _regime_on_live_inputs().to_api()
    assert real["benchmark_is_proxy"] is False
    assert real["benchmark_caveat"] is None

    proxied = _regime_on_live_inputs(
        benchmark="NIFTYBEES", benchmark_table=None, benchmark_index_key=None,
        benchmark_is_proxy=True,
    ).to_api()
    assert proxied["benchmark_is_proxy"] is True
    assert proxied["benchmark_caveat"]


def test_config_documents_the_resolution_and_why_the_flag_is_kept():
    """The TODO is discharged, but the reasoning must survive the resolution.

    Deleting the explanation along with the TODO would mean the next person to point
    BENCHMARK at an ETF has no idea why the caveat exists.
    """
    src = (PROJECT_ROOT / "app" / "config.py").read_text(encoding="utf-8")
    i = src.index("benchmark_is_proxy")
    block = src[max(0, i - 1600) : i]
    assert "RESOLVED" in block, "the resolution is not recorded"
    assert "premium/discount" in block, "the reason the flag exists was deleted"
    assert "risk-off boundary" in block
    # And the VIX TODO is likewise discharged rather than silently dropped.
    # Anchor on the FIELD DEFINITION, not the first mention: "vix_table" also appears
    # in the benchmark comment ("mirrors the vix_table hook"), which found the wrong
    # block and made this test assert against unrelated text.
    j = src.index("vix_table: str | None")
    vblock = src[max(0, j - 1800) : j]
    assert "RESOLVED" in vblock
    assert "vixhistory" in vblock and "503" in vblock


# ========================================================= 4. the squeeze rename
def test_signal_id_and_label_are_the_new_name():
    assert squeeze.NAME == "squeeze"
    assert squeeze.LABEL == "Squeeze"
    assert "squeeze" in registry.SIGNAL_NAMES
    assert "vcp" not in registry.SIGNAL_NAMES
    assert registry.LABELS["squeeze"] == "Squeeze"


def test_squeeze_is_still_a_timing_cell_with_the_same_role():
    assert squeeze.TIMING is True
    assert squeeze.TRADER_SHEET is False
    assert "squeeze" in registry.TIMING_SIGNALS
    assert registry.is_candidate(["squeeze"]) is True


def test_legacy_vcp_id_from_older_scans_maps_to_the_new_label():
    """Older stored dates keep the old id and are still servable by trade_date."""
    assert registry.canonical_name("vcp") == "squeeze"
    assert registry.label_for("vcp") == "Squeeze"
    assert registry.label_for("squeeze") == "Squeeze"
    # An unknown id degrades to itself rather than raising.
    assert registry.label_for("something_new") == "something_new"


def test_no_user_facing_vcp_or_minervini_claim_remains():
    """No shipped SURFACE may claim the old pattern. Comments explaining the rename
    are documentation, not claims, so this checks what a user can actually read:

      * every signal id and display label,
      * string literals in the frontend (what renders on screen),
      * README prose,
      * .env.example.

    Python/TS comments are excluded deliberately -- widening a token allow-list until
    the test passed would have tuned the test to green instead of testing anything.
    """
    offenders: list[str] = []
    pat = re.compile(r"vcp|minervini", re.I)

    # 1. ids and labels -- the values the API actually serves.
    for name in registry.SIGNAL_NAMES:
        assert not pat.search(name), f"signal id {name!r} still carries the old name"
    for label in registry.LABELS.values():
        assert not pat.search(label), f"label {label!r} still carries the old name"

    # 2. frontend string literals: strip // and /* */ comments, then scan quoted text.
    for f in (PROJECT_ROOT / "frontend" / "src").rglob("*.ts*"):
        text = f.read_text(encoding="utf-8")
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        text = re.sub(r"//.*", "", text)
        for lit in re.findall(r"'([^']*)'|\"([^\"]*)\"|`([^`]*)`", text):
            val = next((x for x in lit if x), "")
            if pat.search(val):
                offenders.append(f"{f.relative_to(PROJECT_ROOT)}: rendered string {val!r}")

    # 3. README prose, in full -- it is all user-facing text.
    text = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    for i, line in enumerate(text.splitlines(), 1):
        if pat.search(line):
            offenders.append(f"README.md:{i}: {line.strip()[:88]}")

    # 4. .env.example: the KEY=VALUE lines only, not the comments.
    #
    # A comment saying "renamed from the old VCP_* names, which claimed a pattern the
    # cell never checked" asserts the OPPOSITE of a VCP claim, and a user upgrading an
    # existing .env needs to be told the old names still work as aliases. What must
    # not carry the old name is the configuration surface itself -- the keys.
    env = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    for i, line in enumerate(env.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key = stripped.split("=", 1)[0]
        if pat.search(key):
            offenders.append(f".env.example:{i}: config key {key}")

    assert not offenders, "user-facing VCP/Minervini claims remain:\n" + "\n".join(
        offenders
    )


def test_the_only_remaining_pattern_reference_is_the_future_work_note():
    """One exemption exists, and it is bounded to the signal module's own docstring."""
    doc = squeeze.__doc__ or ""
    hits = [ln for ln in doc.splitlines() if re.search(r"minervini|vcp", ln, re.I)]
    assert hits, "the future-work note went missing"
    joined = " ".join(hits).lower()
    assert "not implemented" in joined or "future work" in doc.lower()


def test_squeeze_docstring_states_what_it_does_and_does_not_detect():
    doc = squeeze.__doc__ or ""
    low = doc.lower()
    assert "contraction" in low and "expansion" in low
    assert "not" in low and "successive" in low
    assert "future work" in low


def test_squeeze_meta_declares_the_unchecked_structure():
    """A fired squeeze must not read as a validated chart pattern."""
    src = (PROJECT_ROOT / "momentum" / "signals" / "squeeze.py").read_text(encoding="utf-8")
    assert 'detects="contraction_then_expansion"' in src
    assert "successive_pullbacks_checked=False" in src


def test_squeeze_config_keys_renamed_with_old_env_names_still_accepted():
    """Renaming a key must not silently drop a tuned .env value.

    pydantic's extra="ignore" would have dropped VCP_ATR_RATIO without a word.
    """
    s = S()
    assert s.squeeze_atr_ratio == 0.70
    assert s.squeeze_vol_mult == 1.5
    assert s.squeeze_lookback == 20
    fields = Settings.model_fields
    for new, old in (
        ("squeeze_atr_ratio", "VCP_ATR_RATIO"),
        ("squeeze_vol_mult", "VCP_VOL_MULT"),
        ("squeeze_lookback", "VCP_LOOKBACK"),
    ):
        alias = fields[new].validation_alias
        assert alias is not None and old in str(alias), f"{new} lost its {old} alias"


def test_slope_lookback_is_separate_from_the_squeeze_cell():
    """The old vcp_lookback was a shared 20-bar slope lookback used by regime and
    pullback. Splitting it is numerically inert but stops two unrelated modules
    reading as though they depend on the squeeze cell's config."""
    s = S()
    assert s.slope_lookback == 20
    assert s.squeeze_lookback == 20
    for f in ("momentum/regime.py", "momentum/signals/pullback.py", "momentum/features.py"):
        src = (PROJECT_ROOT / f).read_text(encoding="utf-8")
        assert "s.vcp_lookback" not in src, f"{f} still reads s.vcp_lookback"
    # And the squeeze cell uses its own key, not the shared one.
    sq = (PROJECT_ROOT / "momentum" / "signals" / "squeeze.py").read_text(encoding="utf-8")
    assert "s.squeeze_lookback" in sq
    assert "s.slope_lookback" not in sq
