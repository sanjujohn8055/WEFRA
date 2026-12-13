"""Database: opening the SQLite file and creating the tables.

Every table uses CREATE TABLE IF NOT EXISTS, so running the pipeline again
never breaks or wipes the database. All loading code uses "upsert"
(INSERT ... ON CONFLICT DO UPDATE), so a record that already exists is
updated instead of duplicated.
"""
import sqlite3
from pathlib import Path

DB_PATH = Path("output") / "wefra.db"

SCHEMA = """
-- One row per product. ingredient_name is the cleaned name we send to openFDA.
CREATE TABLE IF NOT EXISTS products (
    product_id        TEXT PRIMARY KEY,
    product_name      TEXT NOT NULL,
    category          TEXT,
    form              TEXT,
    active_ingredient TEXT,          -- as delivered, e.g. 'Diphenhydramine HCl 50 mg'
    ingredient_name   TEXT,          -- cleaned, e.g. 'diphenhydramine'
    launch_date       TEXT           -- ISO date YYYY-MM-DD
);

-- One row per campaign. Each campaign belongs to one product.
CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id   TEXT PRIMARY KEY,
    product_id    TEXT NOT NULL REFERENCES products(product_id),
    campaign_name TEXT,
    start_date    TEXT,
    end_date      TEXT,
    budget_eur    REAL,
    target_age    TEXT
);

-- One row per social media post. Each post belongs to one campaign.
CREATE TABLE IF NOT EXISTS posts (
    post_id      TEXT PRIMARY KEY,
    campaign_id  TEXT NOT NULL REFERENCES campaigns(campaign_id),
    platform     TEXT,
    published_at TEXT,               -- ISO 'YYYY-MM-DD HH:MM:SS'
    impressions  INTEGER,            -- NULL when the export had no value
    likes        INTEGER
);

-- One row per comment.
-- post_id is NULL when the post does not exist (an "orphan" comment);
-- the original value is kept in orphan_post_id so we never lose it and can
-- re-link the comment if the post arrives in a later delivery.
CREATE TABLE IF NOT EXISTS comments (
    comment_id      TEXT PRIMARY KEY,
    post_id         TEXT REFERENCES posts(post_id),
    orphan_post_id  TEXT,
    author_handle   TEXT,
    created_at      TEXT,
    edited_at       TEXT,
    comment_text    TEXT,            -- cleaned text (HTML entities decoded, trimmed)
    text_hash       TEXT,            -- fingerprint of the cleaned text, used to detect edits
    likes           INTEGER,
    first_delivery  TEXT,            -- delivery folder where we first saw it
    last_delivery   TEXT             -- delivery folder where we last saw it
);

-- The LLM result for each comment. text_hash tells us which version of the
-- text was classified: if the comment text changes, the hashes differ and
-- the comment is classified again.
CREATE TABLE IF NOT EXISTS classifications (
    comment_id       TEXT PRIMARY KEY REFERENCES comments(comment_id),
    text_hash        TEXT NOT NULL,
    topic            TEXT NOT NULL,
    sentiment        TEXT NOT NULL,
    side_effect_flag INTEGER NOT NULL,   -- 1 = true, 0 = false
    reason           TEXT,
    source           TEXT,               -- 'llm', 'llm+safety_net', 'empty', 'fallback'
    model            TEXT,
    classified_at    TEXT
);

-- Cache of LLM answers by text. Many comments have exactly the same text
-- (spam, copy-paste), so we ask the LLM once per unique text.
CREATE TABLE IF NOT EXISTS llm_cache (
    text_hash  TEXT PRIMARY KEY,
    model      TEXT,
    response   TEXT                      -- raw JSON answer from the LLM
);

-- Most reported reactions from openFDA for each ingredient.
CREATE TABLE IF NOT EXISTS openfda_reactions (
    ingredient_name TEXT NOT NULL,
    rank            INTEGER NOT NULL,
    reaction        TEXT NOT NULL,
    report_count    INTEGER NOT NULL,
    fetched_at      TEXT,
    PRIMARY KEY (ingredient_name, reaction)
);

-- Log of every data problem we found and what we did about it.
CREATE TABLE IF NOT EXISTS data_issues (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery   TEXT,
    table_name TEXT,
    record_id  TEXT,
    issue      TEXT,
    action     TEXT,
    UNIQUE (delivery, table_name, record_id, issue)
);

-- One row per processed delivery folder (a simple run history).
CREATE TABLE IF NOT EXISTS pipeline_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery      TEXT,
    started_at    TEXT,
    comments_in   INTEGER,
    new_comments  INTEGER,
    changed_comments INTEGER,
    llm_calls     INTEGER
);
"""


def connect(path=DB_PATH):
    """Open the database (creating the file and tables if needed)."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row          # rows behave like dicts: row["topic"]
    con.execute("PRAGMA foreign_keys = ON")  # SQLite only checks FKs when asked
    con.executescript(SCHEMA)
    return con


def log_issue(con, delivery, table, record_id, issue, action):
    """Write one data problem into data_issues (ignored if already logged)."""
    con.execute(
        "INSERT OR IGNORE INTO data_issues (delivery, table_name, record_id, issue, action) "
        "VALUES (?, ?, ?, ?, ?)",
        (delivery, table, record_id, issue, action),
    )
