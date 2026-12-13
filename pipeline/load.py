"""Load one delivery folder into the database, cleaning every row on the way.

Order matters because of the relationships:
    products -> campaigns -> posts -> comments
A delivery does not have to contain all four files (delivery_2 has no
products.csv), so missing files are simply skipped.

Every problem we fix is written to the data_issues table, so the README and
the report can show exactly what was found and what was done.
"""
import csv
from pathlib import Path

from . import clean
from .db import log_issue


def read_csv(folder, name):
    """Read a CSV into a list of dicts. Returns [] if the file is missing."""
    path = Path(folder) / name
    if not path.exists():
        return []
    # utf-8-sig also removes an invisible BOM at the start, if a tool added one
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _dedupe(rows, key, con, delivery, table):
    """Remove rows whose id appears more than once in the same file.

    If the copies are identical we keep one. If they differ we keep the most
    recently edited one (edited_at is only present for comments).
    """
    by_id = {}
    for row in rows:
        rid = row[key].strip()
        if rid not in by_id:
            by_id[rid] = row
            continue
        old = by_id[rid]
        if old == row:
            log_issue(con, delivery, table, rid, "exact duplicate row", "kept one copy")
        else:
            # keep the copy with the later edited_at ('' sorts before any date)
            new_edit = clean.parse_datetime(row.get("edited_at", "")) or ""
            old_edit = clean.parse_datetime(old.get("edited_at", "")) or ""
            if new_edit > old_edit:
                by_id[rid] = row
            log_issue(con, delivery, table, rid, "same id twice with different content",
                      "kept the most recently edited version")
    return list(by_id.values())


# ---------------------------------------------------------------- products

def load_products(con, folder, delivery):
    rows = _dedupe(read_csv(folder, "products.csv"), "product_id", con, delivery, "products")
    for r in rows:
        pid = clean.normalize_product_id(r["product_id"])
        con.execute(
            """INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(product_id) DO UPDATE SET
                 product_name=excluded.product_name, category=excluded.category,
                 form=excluded.form, active_ingredient=excluded.active_ingredient,
                 ingredient_name=excluded.ingredient_name, launch_date=excluded.launch_date""",
            (pid, r["product_name"].strip(), r["category"].strip(), r["form"].strip(),
             r["active_ingredient"].strip(), clean.ingredient_name(r["active_ingredient"]),
             clean.parse_date(r["launch_date"])),
        )
    return len(rows)


# ---------------------------------------------------------------- campaigns

def load_campaigns(con, folder, delivery):
    rows = _dedupe(read_csv(folder, "campaigns.csv"), "campaign_id", con, delivery, "campaigns")
    known_products = {r[0] for r in con.execute("SELECT product_id FROM products")}
    loaded = 0
    for r in rows:
        cid = r["campaign_id"].strip()
        pid = clean.normalize_product_id(r["product_id"])
        if pid != r["product_id"].strip():
            log_issue(con, delivery, "campaigns", cid, f"product id '{r['product_id']}' has wrong format",
                      f"changed to '{pid}'")
        if pid not in known_products:
            log_issue(con, delivery, "campaigns", cid, f"unknown product '{pid}'", "campaign skipped")
            continue
        if "." in r["budget_eur"]:
            log_issue(con, delivery, "campaigns", cid, f"budget '{r['budget_eur']}' uses German thousands dot",
                      "read as whole euros")
        if "." in r["start_date"] or "." in r["end_date"]:
            log_issue(con, delivery, "campaigns", cid, "date in DD.MM.YYYY format", "converted to ISO")
        con.execute(
            """INSERT INTO campaigns VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(campaign_id) DO UPDATE SET
                 product_id=excluded.product_id, campaign_name=excluded.campaign_name,
                 start_date=excluded.start_date, end_date=excluded.end_date,
                 budget_eur=excluded.budget_eur, target_age=excluded.target_age""",
            (cid, pid, r["campaign_name"].strip(), clean.parse_date(r["start_date"]),
             clean.parse_date(r["end_date"]), clean.parse_int(r["budget_eur"]), r["target_age"].strip()),
        )
        loaded += 1
    return loaded


# ---------------------------------------------------------------- posts

def load_posts(con, folder, delivery):
    rows = _dedupe(read_csv(folder, "posts.csv"), "post_id", con, delivery, "posts")
    known_campaigns = {r[0] for r in con.execute("SELECT campaign_id FROM campaigns")}
    loaded = 0
    for r in rows:
        post_id = r["post_id"].strip()
        cid = r["campaign_id"].strip()
        if cid not in known_campaigns:
            log_issue(con, delivery, "posts", post_id, f"unknown campaign '{cid}'", "post skipped")
            continue
        platform = clean.normalize_platform(r["platform"])
        if platform != r["platform"].strip():
            log_issue(con, delivery, "posts", post_id, f"platform written as '{r['platform']}'",
                      f"changed to '{platform}'")
        if not r["impressions"].strip():
            log_issue(con, delivery, "posts", post_id, "impressions missing",
                      "stored as NULL (unknown), not 0")
        elif "." in r["impressions"]:
            log_issue(con, delivery, "posts", post_id, f"impressions '{r['impressions']}' uses thousands dot",
                      "read as whole number")
        con.execute(
            """INSERT INTO posts VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(post_id) DO UPDATE SET
                 campaign_id=excluded.campaign_id, platform=excluded.platform,
                 published_at=excluded.published_at, impressions=excluded.impressions,
                 likes=excluded.likes""",
            (post_id, cid, platform, clean.parse_datetime(r["published_at"]),
             clean.parse_int(r["impressions"]), clean.parse_int(r["likes"])),
        )
        loaded += 1
    return loaded


# ---------------------------------------------------------------- comments

def load_comments(con, folder, delivery):
    """Insert new comments and update changed ones.

    Returns (rows_in_file, new_ids, changed_ids). Only new and changed
    comments will be sent to the LLM later.
    """
    raw = read_csv(folder, "comments.csv")
    rows = _dedupe(raw, "comment_id", con, delivery, "comments")
    known_posts = {r[0] for r in con.execute("SELECT post_id FROM posts")}
    new_ids, changed_ids = [], []

    for r in rows:
        cid = r["comment_id"].strip()
        text = clean.clean_text(r["comment_text"])
        h = clean.text_hash(text)
        created = clean.parse_datetime(r["created_at"])
        edited = clean.parse_datetime(r["edited_at"])
        likes = clean.parse_int(r["likes"])
        post_id = r["post_id"].strip()

        if not text:
            log_issue(con, delivery, "comments", cid, f"empty text ('{r['comment_text'].strip()}')",
                      "kept; labelled other/neutral without calling the LLM")
        if "&" in r["comment_text"] and text != r["comment_text"].strip():
            log_issue(con, delivery, "comments", cid, "HTML entities in text (e.g. &lt;3)", "decoded")

        # Orphan: the post does not exist. Keep the comment (it may describe a
        # side effect!) but leave post_id empty and remember the original id.
        orphan = None
        if post_id not in known_posts:
            orphan, post_id = post_id, None
            log_issue(con, delivery, "comments", cid, f"post '{orphan}' does not exist",
                      "kept comment, post_id NULL, original id in orphan_post_id")

        existing = con.execute("SELECT text_hash, edited_at FROM comments WHERE comment_id = ?",
                               (cid,)).fetchone()
        if existing is None:
            con.execute(
                "INSERT INTO comments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, post_id, orphan, r["author_handle"].strip(), created, edited,
                 text, h, likes, delivery, delivery),
            )
            new_ids.append(cid)
        elif existing["text_hash"] == h:
            # Same text as before: just refresh likes / last seen. No LLM call.
            con.execute("UPDATE comments SET likes = ?, last_delivery = ?, "
                        "edited_at = COALESCE(?, edited_at) WHERE comment_id = ?",
                        (likes, delivery, edited, cid))
        elif (existing["edited_at"] or "") > (edited or ""):
            # The database already has a newer edit: never go back to an old version.
            log_issue(con, delivery, "comments", cid, "older version of an already edited comment",
                      "ignored, kept the newer text")
        else:
            con.execute(
                """UPDATE comments SET post_id = ?, orphan_post_id = ?, comment_text = ?,
                   text_hash = ?, edited_at = ?, likes = ?, last_delivery = ? WHERE comment_id = ?""",
                (post_id, orphan, text, h, edited, likes, delivery, cid),
            )
            changed_ids.append(cid)

    return len(raw), new_ids, changed_ids


def relink_orphans(con):
    """If a post that was missing arrives later, connect its comments to it."""
    cur = con.execute(
        """UPDATE comments SET post_id = orphan_post_id, orphan_post_id = NULL
           WHERE orphan_post_id IN (SELECT post_id FROM posts)"""
    )
    return cur.rowcount
