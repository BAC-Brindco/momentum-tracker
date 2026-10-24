"""News volume and sentiment per equity, from GDELT's Global Knowledge Graph.

WHAT THIS REPRODUCES
--------------------
Bloomberg's News Publication Count and News Positive / Negative Sentiment Count on a
stock chart: how many stories named the company in each 30-minute slot, how many of
them read positive and how many negative, and the headlines underneath. Daily, it gives
an article count, a "heat" ratio against the stock's own 60-day normal, and an average
story sentiment in [-1, +1] -- the same scale as NEWS_SENTIMENT_DAILY_AVG.

THE SOURCE
----------
GDELT GKG 2.1, one zipped tab-separated file every 15 minutes, free and unthrottled
(the DOC search API, by contrast, returns HTTP 429 at one request per 8 seconds). Each
row is one web article with the organisations GDELT's NLP found in it, with character
offsets (so a repeated name is a repeated entry), a document tone, the locations it
mentions, and the page title. Two feeds: the English GKG, and the translated GKG that
covers non-English press, Hindi and the regional languages included.

MATCHING AN ORGANISATION TO AN ISIN
-----------------------------------
data/news_aliases.csv, built by `cli.py news-aliases` from the classification workbook's
company names, Kite's security names and data/news_aliases_manual.csv. An organisation
string matches when its normalised form EQUALS an alias -- never "contains": "Infosys
Prize In Mathematical Sciences" contains "infosys" and is not Infosys news. Article
titles are also scanned for aliases, because the NLP misses names in short pieces.

The precision rules, each one a misfire in the first live sample (tests/test_news.py
holds a case for every one):
  * A one-word alias ("kaynes", "infosys"), or a short form made by dropping "India"
    ("siemens energy"), only counts on an article with Indian context -- an Indian
    location or publisher. Otherwise the German parent is Siemens Energy India news.
  * A one-word alias is not generated when that word starts another listed company's
    name ("reliance": Reliance Power, Reliance Infrastructure), is an ordinary word
    ("rain", "page", "coal"), or is a global parent's brand ("pfizer", "abbott").
  * Shortening stops at "of": "Central Bank of India" never becomes "central bank".
  * An automatic alias needs one word of four letters: "A C S" and "All E" matched
    stray letters in Vietnamese and French pages.
  * In a headline, an automatic alias must be capitalised, longest phrase first
    ("Reserve Bank of India" is consumed before "bank of india" can match), and a
    one-word one must be followed by a business word -- "Mirza Q2 profit", not
    "Sania Mirza calls ...".
  * Court-judgment archives (indiankanoon.org) are not news.

SENTIMENT
---------
GDELT tone is pos% - neg% of the article's words, scored over the WHOLE document. It is
not entity-level: a negative piece that names a company in passing counts against it.
Stories are classified positive / neutral / negative by fixed tone cut-offs (settings
news_pos_tone / news_neg_tone, calibrated with `cli.py news-calibrate`). The daily
score is the mean label, (pos - neg) / all stories.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import io
import re
import time
import urllib.error
import urllib.request
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

import structlog

from app.config import PROJECT_ROOT, Settings, get_settings
from app.db import connection, fetch_all, fetch_one

log = structlog.get_logger(__name__)

ALIASES_CSV = PROJECT_ROOT / "data" / "news_aliases.csv"
MANUAL_CSV = PROJECT_ROOT / "data" / "news_aliases_manual.csv"
FEEDS = {"en": "gkg", "tr": "translation.gkg"}
SLOT = dt.timedelta(minutes=15)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
UA = "momentum-tracker/1.0 (news volume research)"

csv.field_size_limit(2**31 - 1)

# GKG 2.1 column positions.
C_DATE, C_SOURCE, C_URL, C_V2LOC, C_V2ORG, C_TONE, C_EXTRAS = 1, 3, 4, 10, 14, 15, 26

# Indian publishers whose domain does not end in .in. Only used to establish Indian
# context for one-word aliases; GDELT's own location field catches most of the rest.
INDIAN_DOMAINS = frozenset({
    "livemint.com", "business-standard.com", "moneycontrol.com", "economictimes.com",
    "indiatimes.com", "thehindubusinessline.com", "financialexpress.com",
    "ndtvprofit.com", "ndtv.com", "indianexpress.com", "hindustantimes.com",
    "thehindu.com", "deccanherald.com", "deccanchronicle.com", "news18.com",
    "firstpost.com", "zeebiz.com", "zeenews.com", "business-today.in", "outlookindia.com",
    "thequint.com", "theprint.in", "scroll.in", "telegraphindia.com", "tribuneindia.com",
    "freepressjournal.in", "dnaindia.com", "indiatoday.in", "cnbctv18.com",
    "businessworld.in", "financialexpress.in", "newindianexpress.com", "aninews.in",
    "republicworld.com", "timesnownews.com", "calcuttanews.net", "newkerala.com",
    "devdiscourse.com", "indiainfoline.com", "goodreturns.in", "equitybulls.com",
    "medianama.com", "inc42.com", "yourstory.com", "entrackr.com", "vccircle.com",
})


# ------------------------------------------------------------------- names
_LEGAL = frozenset({"ltd", "limited", "pvt", "private", "plc", "inc", "llp"})
# Trailing words that do not identify a company. Dropped one at a time to make the
# short forms people and the NLP actually write: "Kaynes Technology India Ltd" is
# reported as "Kaynes Technology" and, in Indian context, "Kaynes".
_GENERIC = frozenset({
    "india", "industries", "industry", "inds", "ind", "company", "co", "corporation",
    "corp", "enterprises", "enterprise", "technologies", "technology", "tech",
    "solutions", "services", "international", "global", "group", "holdings", "holding",
    "ventures", "products", "systems", "and", "of", "the", "ltd", "limited",
})
# One-word aliases that are ordinary words or regions: too ambiguous even in Indian
# context. A company called one of these is reached by its longer name.
_COMMON = frozenset({
    "bank", "power", "capital", "finance", "financial", "steel", "cement", "gold",
    "energy", "infra", "infrastructure", "media", "motors", "auto", "pharma", "health",
    "life", "home", "housing", "foods", "food", "textiles", "chemicals", "paper",
    "sugar", "metal", "metals", "oil", "gas", "national", "united", "standard",
    "general", "bharat", "hindustan", "indian", "asian", "eastern", "western",
    "southern", "northern", "royal", "star", "sun", "first", "new", "modern", "super",
    "great", "prime", "future", "vision", "smart", "digital", "data", "cloud", "network",
    "delta", "alpha", "omega", "apex", "ace", "max", "sky", "ocean", "eternal", "fortune",
    "unity", "pioneer", "trust", "shree", "shri", "sri", "jai", "maha", "mega", "insurance",
    # From reviewing the first generated list: English words and place names that
    # are also the short form of some listed company.
    "agri", "amber", "avatar", "avalon", "cupid", "crest", "dollar", "empire", "empower",
    "engineers", "excel", "fact", "felix", "healthcare", "incredible", "insecticides",
    "intense", "kama", "leap", "linc", "magnum", "mercantile", "nile", "odyssey", "onward",
    "pacific", "page", "platinum", "rain", "renaissance", "repro", "responsive", "safari",
    "sangam", "signet", "singer", "solar", "take", "transport", "updater", "wheels", "yogi",
    "zeal", "coal", "container", "dredging", "coastal", "choice", "genesys", "metro",
    "magnum", "midwest", "orient", "precision", "quest", "sonam", "virat", "vaibhav",
    "mohit", "anmol", "aaron", "akiko", "ahimsa", "antarctica", "bhartiya", "hinduja",
    "indiabulls", "birla", "tata", "adani", "mahindra", "bajaj", "godrej", "jindal",
    # Listed Indian arms of global companies whose short name IS the parent's: a
    # Pfizer Inc story is not Pfizer Ltd news. Reached through "abbott india" etc.
    "abbott", "basf", "cummins", "castrol", "gillette", "goodyear", "linde", "novartis",
    "pfizer", "schaeffler", "timken", "whirlpool", "kennametal", "heidelbergcement",
    "huhtamaki", "esab", "jtekt", "orkla", "timex", "nestle", "foseco", "vesuvius", "disa",
    "wendt", "carraro", "expleo", "sagility", "xchanging", "ebix", "mazda", "bosch",
    "siemens", "honeywell", "hitachi", "abb", "3m", "akzo", "bayer", "sanofi", "gsk",
})
_SPLIT_NAME = re.compile(r"\s+-\s+")      # Kite: "ETERNAL - ZOMATO"
# Institutions whose names contain a listed company's name. Read first in titles, and
# never matched as organisations (an exact match could not hit them anyway).
_BLOCK = frozenset({
    "reserve bank of india", "securities and exchange board of india",
    "insurance regulatory and development authority of india", "state bank of pakistan",
    "national stock exchange", "national stock exchange of india", "bombay stock exchange",
    "bank of india act", "central bank of nigeria", "central bank of sri lanka",
    "central bank of egypt", "central bank of russia", "central bank of brazil",
    "central bank of ireland", "central bank of kenya", "central bank of the uae",
})
_BLOCK_MAX = max(len(b.split()) for b in _BLOCK)


def normalise(s: str | None) -> str:
    """Lowercase, '&' -> 'and', punctuation out, no leading 'the', no legal suffix."""
    if not s:
        return ""
    s = s.lower().replace("&", " and ")
    s = re.sub(r"['’`]", "", s)          # Dr. Reddy's -> dr reddys
    s = re.sub(r"[^a-z0-9]+", " ", s)
    toks = s.split()
    if toks and toks[0] == "the":
        toks = toks[1:]
    while toks and toks[-1] in _LEGAL:
        toks.pop()
    return " ".join(toks)


def variants(name: str) -> list[tuple[str, bool]]:
    """(alias, needs Indian context) for the normalised full name, then each shorter
    form after dropping a generic word.

    A form made by dropping "india" needs Indian context: "Siemens Energy India" is
    the listed company, "Siemens Energy" on an Azerbaijani site is the German parent.
    """
    out: list[tuple[str, bool]] = []
    for part in _SPLIT_NAME.split(name or ""):
        toks = normalise(part).split()
        dropped_india = False
        while toks:
            a = " ".join(toks)
            if a not in (o[0] for o in out):
                out.append((a, dropped_india))
            # Stop at "of" / "and": "Central Bank of India" must not shorten to
            # "central bank", which is every country's central bank.
            if toks[-1] not in _GENERIC or (len(toks) > 1 and toks[-2] in {"of", "and"}):
                break
            dropped_india = dropped_india or toks[-1] == "india"
            toks = toks[:-1]
    return [(a, d) for a, d in out if a and a.split()[-1] not in {"and", "of"}]


def build_aliases(companies: list[dict[str, Any]],
                  manual: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
    """companies: [{isin, symbol, names: [str, ...]}]. Returns alias rows, one per alias.

    An alias two companies would both produce is dropped for both: there is no way to
    tell from the organisation string which one an article meant.
    """
    by_alias: dict[str, set[str]] = {}
    kind: dict[tuple[str, str], str] = {}
    first_words: Counter[str] = Counter()
    india_only: set[tuple[str, str]] = set()
    sym = {c["isin"]: c["symbol"] for c in companies}

    for c in companies:
        firsts = set()
        for name in c["names"]:
            vs = variants(name)
            if vs:
                firsts.add(vs[0][0].split()[0])
            for i, (a, needs_india) in enumerate(vs):
                by_alias.setdefault(a, set()).add(c["isin"])
                kind.setdefault((c["isin"], a), "full" if i == 0 else "short")
                if needs_india:
                    india_only.add((c["isin"], a))
        first_words.update(firsts)

    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for a, isins in by_alias.items():
        if len(isins) != 1:
            continue
        isin = next(iter(isins))
        toks = a.split()
        # Initials and fragments ("A C S", "All E") match stray words in every
        # language: an automatic alias needs one word of four letters or more.
        if max(len(t) for t in toks) < 4:
            continue
        if len(toks) == 1:
            # A single word must be distinctive: long enough, not a common word, and
            # not the first word of a second listed company's name.
            if len(a) < 4 or a in _COMMON or a in _GENERIC or first_words[a] > 1:
                continue
        elif len(a) < 5:
            continue
        rows[(isin, a)] = {"isin": isin, "symbol": sym[isin], "alias": a,
                           "kind": kind[(isin, a)],
                           "india_only": len(toks) == 1 or (isin, a) in india_only}

    by_symbol = {c["symbol"].upper(): c["isin"] for c in companies}
    for m in manual or []:
        isin = by_symbol.get((m.get("symbol") or "").strip().upper())
        a = normalise(m.get("alias"))
        if not isin or not a:
            continue
        if (m.get("action") or "add").strip().lower() == "drop":
            rows.pop((isin, a), None)
            continue
        # A curated alias overrides a collision: it was added by someone who knows
        # "ril" means Reliance Industries.
        for k in [k for k in rows if k[1] == a]:
            rows.pop(k)
        rows[(isin, a)] = {"isin": isin, "symbol": sym[isin], "alias": a, "kind": "manual",
                           "india_only": len(a.split()) == 1}
    return sorted(rows.values(), key=lambda r: (r["symbol"], r["alias"]))


def read_manual(path: Path = MANUAL_CSV) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if not (r.get("symbol") or "").startswith("#")]


def write_aliases(rows: list[dict[str, Any]], path: Path = ALIASES_CSV) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["isin", "symbol", "alias", "kind", "india_only"])
        w.writeheader()
        for r in rows:
            w.writerow({**r, "india_only": int(bool(r["india_only"]))})


def companies_from_sources(xlsx: Path | None, settings: Settings | None = None) -> list[dict]:
    """Names per ISIN: the workbook's company name plus Kite's security name."""
    from . import sectors

    s = settings or get_settings()
    names: dict[str, set[str]] = {}
    symbols: dict[str, str] = {}
    for r in fetch_all(
        "SELECT isin, symbol, name FROM mkt.security_master "
        "WHERE (status <> 'delisted' OR status IS NULL) AND isin LIKE 'INE%%'",
        settings=s,
    ):
        symbols[r["isin"]] = r["symbol"]
        if r["name"]:
            names.setdefault(r["isin"], set()).add(r["name"])
    if xlsx:
        import openpyxl

        to_isin = sectors._symbol_to_isin(s)
        wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
        for row in list(wb[wb.sheetnames[0]].iter_rows(values_only=True))[1:]:
            if not row or row[2] != "NSE" or not row[1] or not row[3]:
                continue
            isin = to_isin.get(str(row[3]).strip().upper())
            if isin in symbols:
                names.setdefault(isin, set()).add(str(row[1]))
        wb.close()
    return [{"isin": i, "symbol": symbols[i], "names": sorted(n)} for i, n in names.items()]


# ------------------------------------------------------------------- matching
@dataclass
class Article:
    url: str
    seen_at: dt.datetime
    source: str
    title: str
    orgs: list[str]
    india: bool
    tone: float | None
    pos: float | None
    neg: float | None
    wordcount: int | None


# The word after a one-word company name in a headline that says it is the company:
# "Kaynes shares jump", "Mirza Q2 profit". Without one, "Sania Mirza calls..." and
# "Vipul Maheshwari elevated..." are people, and "From Karz to Taal" is a film.
_CUES = frozenset({
    "shares", "share", "stock", "stocks", "scrip", "ltd", "limited", "q1", "q2", "q3", "q4",
    "results", "result", "profit", "profits", "revenue", "revenues", "earnings", "ipo",
    "order", "orders", "board", "dividend", "bonus", "buyback", "rating", "ratings",
    "target", "targets", "net", "posts", "reports", "bags", "wins", "secures", "signs",
    "acquires", "acquisition", "launches", "announces", "unveils", "stake", "block",
    "deal", "deals", "price", "jumps", "surges", "soars", "falls", "slips", "drops",
    "plunges", "tanks", "rallies", "gains", "hits", "rises", "declines", "zooms",
    "ceo", "md", "chairman", "cfo", "management", "plant", "capex", "fy26", "fy27", "fy28",
    "h1", "h2", "qip", "ofs", "listing", "merger", "demerger", "subsidiary", "arm",
    "group", "sales", "volume", "volumes", "margin", "margins", "guidance", "outlook",
})
# Not news: court-judgment archives list every party to every case.
_EXCLUDED_SOURCES = frozenset({"indiankanoon.org", "casemine.com", "indiacode.nic.in"})


@dataclass
class Matcher:
    # alias -> (isin, needs Indian context, curated)
    aliases: dict[str, tuple[str, bool, bool]] = field(default_factory=dict)
    max_tokens: int = 1

    @classmethod
    def from_rows(cls, rows: Iterable[dict[str, Any]]) -> "Matcher":
        m = cls()
        for r in rows:
            india_only = str(r.get("india_only")).strip().lower() in {"1", "true"}
            m.aliases[r["alias"]] = (r["isin"], india_only, r.get("kind") == "manual")
            m.max_tokens = max(m.max_tokens, len(r["alias"].split()))
        return m

    @classmethod
    def load(cls, path: Path = ALIASES_CSV) -> "Matcher":
        if not path.exists():
            raise FileNotFoundError(f"{path} missing -- run `cli.py news-aliases` first")
        with path.open(encoding="utf-8") as f:
            return cls.from_rows(csv.DictReader(f))

    def match(self, a: Article) -> dict[str, dict[str, Any]]:
        """{isin: {mentions, in_title, matched}} for one article."""
        hits: dict[str, dict[str, Any]] = {}
        if a.source in _EXCLUDED_SOURCES:
            return hits
        for org in a.orgs:
            n = normalise(org)
            got = self.aliases.get(n)
            if got is None or (got[1] and not a.india):
                continue
            h = hits.setdefault(got[0], {"mentions": 0, "in_title": False, "matched": n})
            h["mentions"] += 1
        toks = normalise(a.title).split()
        # Headlines are free text, so an automatic alias must be written as a name
        # there -- every word capitalised. "how reliable data will shape..." is not
        # Reliable Data Services.
        caps = {w.lower().replace("'", "") for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9']*", a.title)
                if w[0].isupper() or w[0].isdigit()}
        # Longest phrase first, and a matched span is consumed, so "Reserve Bank of
        # India" is read as the regulator and never as "bank of india" inside it.
        used = [False] * len(toks)
        for k in range(min(max(self.max_tokens, _BLOCK_MAX), len(toks)), 0, -1):
            for i in range(len(toks) - k + 1):
                if any(used[i:i + k]):
                    continue
                g = " ".join(toks[i:i + k])
                if g in _BLOCK:
                    used[i:i + k] = [True] * k
                    continue
                got = self.aliases.get(g)
                if got is None or (got[1] and not a.india):
                    continue
                isin, _, curated = got
                if not curated:
                    words = [t for t in toks[i:i + k] if len(t) > 1 and t not in {"and", "of"}]
                    if any(t not in caps for t in words):
                        continue
                    nxt = toks[i + k] if i + k < len(toks) else ""
                    if k == 1 and isin not in hits and nxt not in _CUES:
                        continue
                used[i:i + k] = [True] * k
                h = hits.setdefault(isin, {"mentions": 0, "in_title": False, "matched": g})
                h["in_title"] = True
        for h in hits.values():
            h["mentions"] = max(h["mentions"], 1)
        return hits


# ------------------------------------------------------------------- the feed
def floor_slot(t: dt.datetime) -> dt.datetime:
    t = t.astimezone(dt.timezone.utc).replace(second=0, microsecond=0)
    return t - dt.timedelta(minutes=t.minute % 15)


def slots(start: dt.datetime, end: dt.datetime) -> list[dt.datetime]:
    out, t = [], floor_slot(start)
    while t <= end:
        out.append(t)
        t += SLOT
    return out


def file_url(ts: dt.datetime, feed: str, s: Settings) -> str:
    return f"{s.news_gkg_base}/{ts.strftime('%Y%m%d%H%M%S')}.{FEEDS[feed]}.csv.zip"


def fetch(ts: dt.datetime, feed: str, s: Settings, retries: int = 3) -> bytes | None:
    """The zipped file, or None when GDELT has no file for that slot (HTTP 404)."""
    req = urllib.request.Request(file_url(ts, feed, s), headers={"User-Agent": UA})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if attempt == retries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries - 1:
                raise
        time.sleep(2 * (attempt + 1))
    return None


_TITLE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)


def _num(v: str) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse(blob: bytes) -> Iterator[Article]:
    z = zipfile.ZipFile(io.BytesIO(blob))
    with z.open(z.namelist()[0]) as raw:
        for r in csv.reader(io.TextIOWrapper(raw, encoding="utf-8", errors="replace"),
                            delimiter="\t", quoting=csv.QUOTE_NONE):
            if len(r) <= C_EXTRAS or not r[C_URL].startswith("http"):
                continue
            orgs = [o.rsplit(",", 1)[0] for o in r[C_V2ORG].split(";") if o]
            m = _TITLE.search(r[C_EXTRAS])
            title = html.unescape(m.group(1)).strip() if m else ""
            if not orgs and not title:
                continue
            src = r[C_SOURCE].lower()
            tone = r[C_TONE].split(",")
            try:
                seen = dt.datetime.strptime(r[C_DATE], "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
            except ValueError:
                continue
            yield Article(
                url=r[C_URL][:2000], seen_at=seen, source=src, title=title[:500], orgs=orgs,
                india=("#IN#" in r[C_V2LOC]) or src.endswith(".in") or src in INDIAN_DOMAINS,
                tone=_num(tone[0]) if tone else None,
                pos=_num(tone[1]) if len(tone) > 1 else None,
                neg=_num(tone[2]) if len(tone) > 2 else None,
                wordcount=int(_num(tone[6]) or 0) if len(tone) > 6 else None,
            )


def matched_rows(blob: bytes, matcher: Matcher) -> tuple[int, list[tuple]]:
    """(articles read, rows to store) for one file."""
    n, out = 0, []
    for a in parse(blob):
        n += 1
        for isin, h in matcher.match(a).items():
            out.append((isin, a.url, a.seen_at, a.source, a.title, a.tone, a.pos, a.neg,
                        a.wordcount, min(h["mentions"], 32767), h["in_title"], h["matched"]))
    return n, out


# ------------------------------------------------------------------- ingest
_ART_COLS = ("isin", "url", "seen_at", "source", "title", "tone", "pos", "neg",
             "wordcount", "mentions", "in_title", "matched")


def _store(results: list[dict], s: Settings) -> None:
    """Write one batch of processed files: articles first, then their news_file rows,
    in one transaction -- a file is never marked done without its articles."""
    with connection(s, writable=True) as conn, conn.cursor() as cur:
        cur.execute("CREATE TEMP TABLE news_in (LIKE momentum.news_article) ON COMMIT DROP")
        with cur.copy(f"COPY news_in ({', '.join(_ART_COLS)}) FROM STDIN") as cp:
            for res in results:
                for row in res["rows"]:
                    cp.write_row(row)
        # First sighting wins: GDELT occasionally re-emits a URL in a later slot.
        cur.execute(
            f"INSERT INTO momentum.news_article ({', '.join(_ART_COLS)}) "
            f"SELECT DISTINCT ON (isin, url) {', '.join(_ART_COLS)} FROM news_in "
            "ORDER BY isin, url, seen_at ON CONFLICT (isin, url) DO NOTHING"
        )
        cur.executemany(
            """
            INSERT INTO momentum.news_file (file_ts, feed, status, rows_read, matched, error)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (file_ts, feed) DO UPDATE SET status = EXCLUDED.status,
                rows_read = EXCLUDED.rows_read, matched = EXCLUDED.matched,
                error = EXCLUDED.error, processed_at = now()
            """,
            [(r["ts"], r["feed"], r["status"], r["read"], len(r["rows"]), r["error"])
             for r in results],
        )


def ingest(hours: int | None = None, days: int | None = None, now: dt.datetime | None = None,
           feeds: tuple[str, ...] = ("en", "tr"), workers: int = 8, batch: int = 48,
           settings: Settings | None = None,
           on_batch: Callable[[dict], None] | None = None) -> dict:
    """Process every GKG slot in the window not already stored. Idempotent."""
    s = settings or get_settings()
    matcher = Matcher.load()
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    span = dt.timedelta(days=days) if days else dt.timedelta(hours=hours or s.news_lookback_hours)
    end = floor_slot(now)
    start = end - span
    done = {(r["file_ts"], r["feed"]) for r in fetch_all(
        "SELECT file_ts, feed FROM momentum.news_file "
        "WHERE file_ts >= %s AND status IN ('ok', 'missing')", (start,), settings=s)}
    todo = [(t, f) for t in slots(start, end) for f in feeds if (t, f) not in done]
    young = now - dt.timedelta(minutes=s.news_missing_after_minutes)

    def work(item: tuple[dt.datetime, str]) -> dict:
        ts, feed = item
        res = {"ts": ts, "feed": feed, "status": "ok", "read": 0, "rows": [], "error": None}
        try:
            blob = fetch(ts, feed, s)
            if blob is None:
                res["status"] = "pending" if ts > young else "missing"
            else:
                res["read"], res["rows"] = matched_rows(blob, matcher)
        except Exception as exc:  # noqa: BLE001 -- one bad file must not stop the run
            res["status"], res["error"] = "error", f"{type(exc).__name__}: {exc}"[:500]
        return res

    totals = Counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i in range(0, len(todo), batch):
            results = list(pool.map(work, todo[i:i + batch]))
            keep = [r for r in results if r["status"] != "pending"]
            if keep:
                _store(keep, s)
            for r in results:
                totals[r["status"]] += 1
                totals["articles"] += r["read"]
                totals["matched"] += len(r["rows"])
            if on_batch:
                on_batch({"upto": todo[min(i + batch, len(todo)) - 1][0], **totals})
    pruned = prune(s)
    return {"from": start, "to": end, "files": len(todo), "pruned": pruned, **totals}


def prune(s: Settings) -> int:
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=s.news_retention_days)
    with connection(s, writable=True) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM momentum.news_article WHERE seen_at < %s", (cutoff,))
        n = cur.rowcount
        cur.execute("DELETE FROM momentum.news_file WHERE file_ts < %s", (cutoff,))
    return n


# ------------------------------------------------------------------- serve
def _label_sql(s: Settings) -> str:
    return (f"CASE WHEN tone >= {float(s.news_pos_tone)} THEN 1 "
            f"WHEN tone <= {float(s.news_neg_tone)} THEN -1 ELSE 0 END")


def label(tone: float | None, s: Settings) -> int:
    if tone is None:
        return 0
    return 1 if tone >= s.news_pos_tone else -1 if tone <= s.news_neg_tone else 0


def status(settings: Settings | None = None) -> dict:
    """When the feed was last processed, so the UI can say how fresh the counts are."""
    s = settings or get_settings()
    try:
        r = fetch_one(
            "SELECT max(file_ts) FILTER (WHERE status = 'ok') AS last_ok, "
            "count(*) FILTER (WHERE status = 'error' AND file_ts > now() - interval '1 day') "
            "AS errors_24h FROM momentum.news_file", settings=s)
    except Exception as exc:  # noqa: BLE001
        log.warning("news_table_unavailable", error=type(exc).__name__)
        return {"available": False, "last_slot": None, "errors_24h": 0}
    return {"available": bool(r and r["last_ok"]),
            "last_slot": r["last_ok"].isoformat() if r and r["last_ok"] else None,
            "errors_24h": int(r["errors_24h"] or 0) if r else 0}


def for_isin(isin: str, days: int = 7, bin_minutes: int = 30, daily_days: int = 30,
             headlines: int = 60, settings: Settings | None = None) -> dict:
    """The Snapshot news block: intraday bins, daily series, headlines, a summary."""
    s = settings or get_settings()
    st = status(s)
    thresholds = {"pos": s.news_pos_tone, "neg": s.news_neg_tone}
    empty = {"available": False, "isin": isin, "status": st, "thresholds": thresholds}
    if not st["available"]:
        return empty
    lab = _label_sql(s)
    bin_s = int(bin_minutes) * 60
    bins = fetch_all(
        f"""
        SELECT (floor(extract(epoch FROM seen_at) / {bin_s}) * {bin_s})::bigint AS t,
               count(*) AS n,
               count(*) FILTER (WHERE {lab} = 1) AS pos,
               count(*) FILTER (WHERE {lab} = -1) AS neg
          FROM momentum.news_article
         WHERE isin = %s AND seen_at >= now() - make_interval(days => %s)
         GROUP BY 1 ORDER BY 1
        """, (isin, days), settings=s)
    daily = fetch_all(
        f"""
        SELECT (seen_at AT TIME ZONE 'Asia/Kolkata')::date AS d, count(*) AS n,
               count(*) FILTER (WHERE {lab} = 1) AS pos,
               count(*) FILTER (WHERE {lab} = -1) AS neg,
               avg(tone) AS tone
          FROM momentum.news_article
         WHERE isin = %s AND seen_at >= now() - make_interval(days => %s)
         GROUP BY 1 ORDER BY 1
        """, (isin, max(daily_days, s.news_baseline_days + 1)), settings=s)
    heads = fetch_all(
        """
        SELECT seen_at, source, title, url, tone, mentions, in_title
          FROM momentum.news_article
         WHERE isin = %s AND seen_at >= now() - make_interval(days => %s)
         ORDER BY in_title DESC, seen_at DESC LIMIT %s
        """, (isin, daily_days, headlines * 4), settings=s)
    # Headline stories first, but one row per title: syndicated copies of the same
    # wire story would otherwise fill the list.
    seen_titles, head_rows = set(), []
    for h in sorted(heads, key=lambda h: h["seen_at"], reverse=True):
        key = normalise(h["title"]) or h["url"]
        if key in seen_titles:
            continue
        seen_titles.add(key)
        head_rows.append({
            "seen_at": h["seen_at"].isoformat(), "source": h["source"],
            "title": h["title"] or h["url"], "url": h["url"],
            "tone": None if h["tone"] is None else round(float(h["tone"]), 2),
            "label": label(h["tone"], s), "mentions": h["mentions"], "in_title": h["in_title"],
        })
        if len(head_rows) >= headlines:
            break

    today = dt.datetime.now(IST).date()
    by_day = {r["d"]: r for r in daily}
    base = [by_day[d]["n"] if d in by_day else 0
            for d in (today - dt.timedelta(days=k) for k in range(1, s.news_baseline_days + 1))]
    mean = sum(base) / len(base) if base else 0.0
    t = by_day.get(today)
    week = [by_day[d] for d in (today - dt.timedelta(days=k) for k in range(7)) if d in by_day]
    n7 = sum(r["n"] for r in week)

    def sent(rows: list[dict]) -> float | None:
        n = sum(r["n"] for r in rows)
        return None if not n else round((sum(r["pos"] for r in rows) - sum(r["neg"] for r in rows)) / n, 3)

    return {
        "available": True, "isin": isin, "status": st, "thresholds": thresholds,
        "bin_minutes": bin_minutes,
        "bins": {"t": [int(r["t"]) for r in bins], "n": [r["n"] for r in bins],
                 "pos": [r["pos"] for r in bins], "neg": [r["neg"] for r in bins]},
        "daily": {"d": [r["d"].isoformat() for r in daily], "n": [r["n"] for r in daily],
                  "pos": [r["pos"] for r in daily], "neg": [r["neg"] for r in daily],
                  "sentiment": [sent([r]) for r in daily]},
        "summary": {
            "today": t["n"] if t else 0, "today_pos": t["pos"] if t else 0,
            "today_neg": t["neg"] if t else 0, "sentiment_today": sent([t]) if t else None,
            "last_7d": n7, "sentiment_7d": sent(week),
            "baseline_daily": round(mean, 2),
            "heat": None if mean == 0 else round((t["n"] if t else 0) / mean, 2),
        },
        "headlines": head_rows,
    }


def board(settings: Settings | None = None) -> dict:
    """The latest shortlist with each name's news volume and sentiment."""
    s = settings or get_settings()
    st = status(s)
    if not st["available"]:
        return {"available": False, "status": st, "as_of": None, "rows": []}
    lab = _label_sql(s)
    rows = fetch_all(
        f"""
        WITH c AS (
            SELECT isin, symbol, rank, trade_date FROM momentum.candidate
             WHERE trade_date = (SELECT max(trade_date) FROM momentum.candidate)),
        a AS (
            SELECT n.isin, (n.seen_at AT TIME ZONE 'Asia/Kolkata')::date AS d,
                   {lab} AS lab, n.title, n.seen_at, n.source, n.url
              FROM momentum.news_article n JOIN c USING (isin)
             WHERE n.seen_at >= now() - make_interval(days => %(base)s + 1))
        SELECT c.isin, c.symbol, c.rank, c.trade_date,
               count(a.*) FILTER (WHERE a.seen_at >= now() - interval '24 hours') AS n_24h,
               count(a.*) FILTER (WHERE a.seen_at >= now() - interval '7 days') AS n_7d,
               count(a.*) FILTER (WHERE a.seen_at < now() - interval '24 hours')::float
                   / %(base)s AS base_daily,
               count(a.*) FILTER (WHERE a.seen_at >= now() - interval '7 days' AND a.lab = 1) AS pos_7d,
               count(a.*) FILTER (WHERE a.seen_at >= now() - interval '7 days' AND a.lab = -1) AS neg_7d,
               count(a.*) FILTER (WHERE a.seen_at >= now() - interval '24 hours' AND a.lab = 1) AS pos_24h,
               count(a.*) FILTER (WHERE a.seen_at >= now() - interval '24 hours' AND a.lab = -1) AS neg_24h,
               (array_agg(a.title ORDER BY a.seen_at DESC) FILTER (WHERE a.title <> ''))[1] AS last_title,
               (array_agg(a.url ORDER BY a.seen_at DESC))[1] AS last_url,
               max(a.seen_at) AS last_seen
          FROM c LEFT JOIN a USING (isin)
         GROUP BY c.isin, c.symbol, c.rank, c.trade_date
         ORDER BY c.rank
        """, {"base": s.news_baseline_days}, settings=s)
    out = []
    for r in rows:
        base = float(r["base_daily"] or 0)
        out.append({
            "isin": r["isin"], "symbol": r["symbol"], "rank": r["rank"],
            "n_24h": r["n_24h"], "n_7d": r["n_7d"], "baseline_daily": round(base, 2),
            "heat": None if base == 0 else round(r["n_24h"] / base, 2),
            "pos_24h": r["pos_24h"], "neg_24h": r["neg_24h"],
            "pos_7d": r["pos_7d"], "neg_7d": r["neg_7d"],
            "sentiment_7d": None if not r["n_7d"] else round((r["pos_7d"] - r["neg_7d"]) / r["n_7d"], 3),
            "last_title": r["last_title"], "last_url": r["last_url"],
            "last_seen": r["last_seen"].isoformat() if r["last_seen"] else None,
        })
    return {"available": True, "status": st,
            "as_of": rows[0]["trade_date"].isoformat() if rows else None, "rows": out}


def calibrate(days: int = 60, settings: Settings | None = None) -> dict:
    """Tone quantiles of the matched corpus, to set news_pos_tone / news_neg_tone."""
    s = settings or get_settings()
    r = fetch_one(
        """
        SELECT count(*) AS n,
               percentile_cont(ARRAY[0.1, 0.2, 0.25, 0.5, 0.75, 0.8, 0.9])
                   WITHIN GROUP (ORDER BY tone) AS q,
               avg(tone) AS mean
          FROM momentum.news_article WHERE seen_at >= now() - make_interval(days => %s)
        """, (days,), settings=s)
    lab = _label_sql(s)
    split = fetch_one(
        f"SELECT count(*) FILTER (WHERE {lab} = 1) AS pos, count(*) FILTER (WHERE {lab} = -1) AS neg, "
        "count(*) AS n FROM momentum.news_article WHERE seen_at >= now() - make_interval(days => %s)",
        (days,), settings=s)
    return {"n": r["n"], "mean": r["mean"],
            "quantiles": dict(zip(["p10", "p20", "p25", "p50", "p75", "p80", "p90"], r["q"] or [])),
            "current": {"pos_tone": s.news_pos_tone, "neg_tone": s.news_neg_tone,
                        "pos_share": split["pos"] / split["n"] if split["n"] else None,
                        "neg_share": split["neg"] / split["n"] if split["n"] else None}}
