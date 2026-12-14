"""Database: opening the connection and creating the tables.

Two database engines are supported, with the same SQL:
  * SQLite (default): a file, output/wefra.db. Nothing to install.
  * PostgreSQL: used when DATABASE_URL is set, e.g. in Docker
    (DATABASE_URL=postgresql://wefra:wefra@db:5432/wefra). Needs `pip install psycopg[binary]`.

All SQL in the project is written so both engines understand it: "?" placeholders
(translated for PostgreSQL below) and INSERT ... ON CONFLICT for upserts.

Every table uses CREATE TABLE IF NOT EXISTS, so running the pipeline again
never breaks or wipes the database. All loading code uses "upsert"
(INSERT ... ON CONFLICT DO UPDATE), so a record that already exists is
updated instead of duplicated.
"""
import os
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
    """Open the database (creating the tables if needed).

    PostgreSQL if the DATABASE_URL environment variable is set, otherwise SQLite.
    """
    url = os.getenv("DATABASE_URL")
    if url and url.startswith("postgres"):
        return PostgresConnection(url)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row          # rows behave like dicts: row["topic"]
    con.execute("PRAGMA foreign_keys = ON")  # SQLite only checks FKs when asked
    con.executescript(SCHEMA)
    return con


class Row(tuple):
    """A result row that works like sqlite3.Row: row[0] and row["name"] both work."""
    def __new__(cls, names, values):
        row = super().__new__(cls, values)
        row._names = names
        return row

    def __getitem__(self, key):
        if isinstance(key, str):
            return super().__getitem__(self._names.index(key))
        return super().__getitem__(key)

    def keys(self):
        return list(self._names)


class PostgresConnection:
    """A small wrapper so PostgreSQL can be used exactly like the sqlite3 connection:
    con.execute(sql, params), con.commit(), con.close().

    The only translation needed: SQLite writes placeholders as "?", psycopg as "%s".
    """
    def __init__(self, url):
        import psycopg  # only needed for PostgreSQL, so imported here
        self._con = psycopg.connect(url, row_factory=self._row_factory)
        # Same tables as SQLite; only the auto-numbered id column is written differently.
        self._con.execute(SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY"))
        self._con.commit()

    @staticmethod
    def _row_factory(cursor):
        names = [c.name for c in cursor.description] if cursor.description else []
        return lambda values: Row(names, values)

    def execute(self, sql, params=()):
        return self._con.execute(sql.replace("?", "%s"), params)

    def commit(self):
        self._con.commit()

    def close(self):
        self._con.close()


def log_issue(con, delivery, table, record_id, issue, action):
    """Write one data problem into data_issues (ignored if already logged)."""
    con.execute(
        "INSERT INTO data_issues (delivery, table_name, record_id, issue, action) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        (delivery, table, record_id, issue, action),
    )
