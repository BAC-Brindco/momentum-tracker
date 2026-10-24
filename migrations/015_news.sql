-- News volume and sentiment per equity, from the GDELT Global Knowledge Graph (GKG 2.1).
--
-- WHAT A ROW MEANS
-- One article matched to one ISIN. GDELT publishes a GKG file every 15 minutes; each
-- row there is one web article with the organisations its NLP found, a document tone
-- and the page title. momentum/news.py matches the organisation names (and the title)
-- against data/news_aliases.csv and writes a row per (article, matched ISIN). An
-- article naming two listed companies is two rows: it is news for both.
--
-- seen_at IS GDELT'S CRAWL SLOT, NOT THE PUBLISH TIME
-- The GKG DATE column is the 15-minute batch the article was processed in. GDELT does
-- not carry the publisher's timestamp, so intraday bins are "when GDELT saw it",
-- typically within 15-30 minutes of publication for the big Indian outlets.
--
-- TONE IS PER ARTICLE, NOT PER COMPANY
-- GDELT scores the whole document (positive words minus negative words, percent of
-- word count). A negative article that mentions a company once in passing counts
-- against it. `mentions` and `in_title` exist so the reader -- and the sentiment
-- count -- can weight a headline story above a passing mention.

CREATE TABLE IF NOT EXISTS momentum.news_article (
    isin        text        NOT NULL,
    url         text        NOT NULL,
    seen_at     timestamptz NOT NULL,      -- GDELT batch slot, UTC
    source      text,                      -- publisher domain, e.g. livemint.com
    title       text,
    tone        real,                      -- GDELT V2Tone: pos - neg, % of words
    pos         real,                      -- % positive words
    neg         real,                      -- % negative words
    wordcount   integer,
    mentions    smallint    NOT NULL,      -- times the company is named in the text
    in_title    boolean     NOT NULL,      -- an alias appears in the headline
    matched     text        NOT NULL,      -- the alias that matched, for auditing
    PRIMARY KEY (isin, url)
);
CREATE INDEX IF NOT EXISTS news_article_isin_seen_ix
    ON momentum.news_article (isin, seen_at DESC);
CREATE INDEX IF NOT EXISTS news_article_seen_ix
    ON momentum.news_article (seen_at);

-- One row per GKG file processed, so the hourly job knows where it left off and a
-- missed run catches up instead of leaving a hole. status: ok | missing (GDELT never
-- published that slot, which happens) | error. feed: 'en' is the English-language
-- GKG, 'tr' GDELT's machine-translated feed (Hindi, Marathi, Tamil, ... press).
CREATE TABLE IF NOT EXISTS momentum.news_file (
    file_ts      timestamptz NOT NULL,
    feed         text        NOT NULL,
    status       text        NOT NULL,
    rows_read    integer,
    matched      integer,
    processed_at timestamptz NOT NULL DEFAULT now(),
    error        text,
    PRIMARY KEY (file_ts, feed)
);

ALTER TABLE momentum.news_article ENABLE ROW LEVEL SECURITY;
ALTER TABLE momentum.news_file ENABLE ROW LEVEL SECURITY;
