"""GDELT news matching: the rules that keep an article on the right company.

Every case here is one the first live sample got wrong (or nearly did) -- see the
module docstring of momentum/news.py. No database: the matcher and parser are pure.
"""

from __future__ import annotations

import datetime as dt
import io
import zipfile

from app.config import get_settings
from momentum import news

COMPANIES = [
    {"isin": "INE002A01018", "symbol": "RELIANCE", "names": ["Reliance Industries Ltd", "RELIANCE INDUSTRIES"]},
    {"isin": "INE036A01016", "symbol": "RELINFRA", "names": ["Reliance Infrastructure Ltd"]},
    {"isin": "INE614G01033", "symbol": "RPOWER", "names": ["Reliance Power Ltd"]},
    {"isin": "INE918Z01012", "symbol": "KAYNES", "names": ["Kaynes Technology India Ltd", "KAYNES TECHNOLOGY IND"]},
    {"isin": "INE009A01021", "symbol": "INFY", "names": ["Infosys Ltd"]},
    {"isin": "INE483A01010", "symbol": "CENTRALBK", "names": ["Central Bank of India"]},
    {"isin": "INE084A01016", "symbol": "BANKINDIA", "names": ["Bank of India"]},
    {"isin": "INE087A01019", "symbol": "ENRIN", "names": ["Siemens Energy India Ltd"]},
    {"isin": "INE758T01015", "symbol": "ETERNAL", "names": ["Eternal Ltd", "ETERNAL - ZOMATO"]},
    {"isin": "INE111A01011", "symbol": "MIRZAINT", "names": ["Mirza International Ltd"]},
    {"isin": "INE222A01011", "symbol": "ACSTECH", "names": ["A C S Technologies Ltd"]},
    {"isin": "INE333A01011", "symbol": "RAIN", "names": ["Rain Industries Ltd"]},
]
MANUAL = [{"symbol": "RELIANCE", "alias": "RIL", "action": "add"},
          {"symbol": "ETERNAL", "alias": "Eternal", "action": "add"}]


def _matcher() -> news.Matcher:
    return news.Matcher.from_rows(
        [{**r, "india_only": int(r["india_only"])} for r in news.build_aliases(COMPANIES, MANUAL)])


def _art(orgs=(), title="", india=True, source="livemint.com") -> news.Article:
    return news.Article(url="https://x/1", seen_at=dt.datetime(2026, 10, 24, tzinfo=dt.timezone.utc),
                        source=source, title=title, orgs=list(orgs), india=india,
                        tone=0.0, pos=0.0, neg=0.0, wordcount=500)


def _symbols(hits: dict) -> set[str]:
    by_isin = {c["isin"]: c["symbol"] for c in COMPANIES}
    return {by_isin[i] for i in hits}


# ---------------------------------------------------------------- normalising
def test_normalise_strips_legal_suffix_punctuation_and_the():
    assert news.normalise("The Reliance Industries Ltd.") == "reliance industries"
    assert news.normalise("Dr. Reddy's Laboratories Limited") == "dr reddys laboratories"
    assert news.normalise("Larsen & Toubro") == "larsen and toubro"


def test_variants_drop_generic_words_but_stop_at_of():
    names = [a for a, _ in news.variants("Kaynes Technology India Ltd")]
    assert names == ["kaynes technology india", "kaynes technology", "kaynes"]
    # "Central Bank of India" must not become "central bank".
    assert [a for a, _ in news.variants("Central Bank of India")] == ["central bank of india"]


def test_kite_dash_names_split_into_both_parts():
    assert {a for a, _ in news.variants("ETERNAL - ZOMATO")} == {"eternal", "zomato"}


# ---------------------------------------------------------------- alias rules
def test_one_word_alias_dropped_when_it_starts_another_company():
    aliases = {r["alias"]: r["symbol"] for r in news.build_aliases(COMPANIES, MANUAL)}
    assert "reliance" not in aliases          # Reliance Power, Reliance Infrastructure
    assert aliases["reliance industries"] == "RELIANCE"
    assert aliases["ril"] == "RELIANCE"       # curated
    assert aliases["kaynes"] == "KAYNES"


def test_common_words_and_initials_are_not_aliases():
    aliases = {r["alias"] for r in news.build_aliases(COMPANIES, [])}
    assert "rain" not in aliases and "eternal" not in aliases   # ordinary words
    assert "a c s" not in aliases and "a c s technologies" in aliases


def test_curated_alias_beats_the_common_word_list():
    aliases = {r["alias"]: r["symbol"] for r in news.build_aliases(COMPANIES, MANUAL)}
    assert aliases["eternal"] == "ETERNAL"


def test_dropping_india_marks_the_alias_india_only():
    rows = {r["alias"]: r for r in news.build_aliases(COMPANIES, MANUAL)}
    assert rows["siemens energy"]["india_only"] is True
    assert rows["siemens energy india"]["india_only"] is False


# ---------------------------------------------------------------- matching
def test_org_must_equal_an_alias_not_contain_it():
    m = _matcher()
    assert _symbols(m.match(_art(["Infosys Prize In Mathematical Sciences"]))) == set()
    assert _symbols(m.match(_art(["Infosys Ltd", "Infosys"]))) == {"INFY"}
    assert m.match(_art(["Infosys", "Infosys", "Infosys"]))["INE009A01021"]["mentions"] == 3


def test_india_only_alias_needs_indian_context():
    m = _matcher()
    assert _symbols(m.match(_art(["Siemens Energy"], india=False))) == set()
    assert _symbols(m.match(_art(["Siemens Energy"], india=True))) == {"ENRIN"}
    assert _symbols(m.match(_art(["Kaynes"], india=False))) == set()


def test_reserve_bank_of_india_headline_is_not_bank_of_india():
    m = _matcher()
    assert _symbols(m.match(_art(title="Reserve Bank of India holds the repo rate"))) == set()
    assert _symbols(m.match(_art(title="Bank of India Q2 profit rises"))) == {"BANKINDIA"}


def test_one_word_headline_match_needs_capital_and_a_cue():
    m = _matcher()
    assert _symbols(m.match(_art(title="Kaynes shares jump 8% on order win"))) == {"KAYNES"}
    assert _symbols(m.match(_art(title="Sania Mirza calls them the best players"))) == set()
    assert _symbols(m.match(_art(title="Mirza Q2 profit doubles"))) == {"MIRZAINT"}


def test_lowercase_phrase_in_headline_is_not_a_name():
    rows = news.build_aliases(
        COMPANIES + [{"isin": "INE444A01011", "symbol": "RELIABLE", "names": ["Reliable Data Services Ltd"]}], [])
    m = news.Matcher.from_rows([{**r, "india_only": int(r["india_only"])} for r in rows])
    assert m.match(_art(title="How reliable data will shape food procurement")) == {}


def test_court_archive_is_not_news():
    m = _matcher()
    assert m.match(_art(["Reliance Industries Ltd"], source="indiankanoon.org")) == {}


def test_title_only_match_counts_one_mention():
    h = _matcher().match(_art(title="Reliance Industries Q2: what to expect"))
    assert h["INE002A01018"] == {"mentions": 1, "in_title": True, "matched": "reliance industries"}


# ---------------------------------------------------------------- feed + parse
def _gkg_zip(rows: list[list[str]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.gkg.csv", "\n".join("\t".join(r) for r in rows))
    return buf.getvalue()


def _gkg_row(url, orgs, title, loc="1#India#IN#IN##20#77#IN", source="livemint.com"):
    r = [""] * 27
    r[0], r[1], r[2], r[3], r[4] = "id", "20261024081500", "1", source, url
    r[10], r[14] = loc, orgs
    r[15] = "-2.5,1.5,4.0,5.5,20,0,800"
    r[26] = f"<PAGE_TITLE>{title}</PAGE_TITLE>"
    return r


def test_parse_reads_orgs_tone_title_and_india_context():
    blob = _gkg_zip([
        _gkg_row("https://a/1", "Infosys Ltd,10;Infosys,200", "Infosys &amp; peers"),
        _gkg_row("https://a/2", "Siemens Energy,5", "Grid deal", loc="1#Germany#GM#GM##51#9#GM",
                 source="reuters.com"),
    ])
    arts = list(news.parse(blob))
    assert [a.orgs for a in arts] == [["Infosys Ltd", "Infosys"], ["Siemens Energy"]]
    assert arts[0].title == "Infosys & peers" and arts[0].india and not arts[1].india
    assert (arts[0].tone, arts[0].pos, arts[0].neg, arts[0].wordcount) == (-2.5, 1.5, 4.0, 800)
    assert arts[0].seen_at == dt.datetime(2026, 10, 24, 8, 15, tzinfo=dt.timezone.utc)
    n, rows = news.matched_rows(blob, _matcher())
    assert n == 2 and [(r[0], r[9]) for r in rows] == [("INE009A01021", 2)]


def test_slots_are_aligned_quarter_hours():
    t0 = dt.datetime(2026, 10, 24, 8, 7, tzinfo=dt.timezone.utc)
    got = news.slots(t0, t0 + dt.timedelta(minutes=40))
    assert [s.strftime("%H%M") for s in got] == ["0800", "0815", "0830", "0845"]
    assert news.file_url(got[0], "tr", get_settings()).endswith("20261024080000.translation.gkg.csv.zip")


def test_story_labels_use_the_tone_cutoffs():
    s = get_settings()
    assert news.label(s.news_pos_tone, s) == 1
    assert news.label(s.news_neg_tone, s) == -1
    assert news.label((s.news_pos_tone + s.news_neg_tone) / 2, s) == 0
    assert news.label(None, s) == 0
