"""Build the web report: one self-contained HTML file, output/report.html.

No web server or extra package is needed: open the file in any browser.
All numbers come from SQL queries on the database, so the report is always
in sync with the latest pipeline run.
"""
from datetime import datetime
from html import escape
from pathlib import Path

import csv

from .classify import safety_net_hit
from .symptoms import symptoms_in

REPORT_PATH = Path("output") / "report.html"

# Colors: blue = positive, gray = neutral, red = negative (two opposite hues
# with a neutral middle, readable for color-blind people; every bar also
# shows its numbers on hover and in the table below it).
COLORS = {"positive": "#257de0", "neutral": "#bdbdbd", "negative": "#ec4647"}


def _rows(con, sql, params=()):
    return [dict(r) for r in con.execute(sql, params)]


# One fixed color per topic (the same topic always has the same color).
TOPIC_COLORS = {"effect": "#257de0", "side_effect": "#f47230", "price_availability": "#00b894",
                "usage_question": "#f2a600", "other": "#bdbdbd", "spam": "#6a4ce2"}


def _stacked_bar(parts, total):
    """One horizontal 100% bar. parts = [(label, value, color), ...].
    Hovering a segment shows its label, count and share."""
    return '<div class="bar">' + "".join(
        f'<span class="seg" style="width:{100 * v / total:.2f}%;background:{c}" '
        f'title="{escape(label)}: {v} of {total} ({100 * v / total:.0f}%)"></span>'
        for label, v, c in parts if v) + "</div>"


def _legend(items):
    return '<div class="legend">' + "".join(
        f'<span class="key"><i style="background:{c}"></i>{escape(label)}</span>' for label, c in items) + "</div>"


def _pipeline_diagram(con):
    """The whole pipeline as boxes and arrows, with live numbers from the database."""
    one = lambda sql: con.execute(sql).fetchone()[0]
    steps = [
        ("CSV exports", f"{one('SELECT COUNT(DISTINCT delivery) FROM pipeline_runs')} delivery folders"),
        ("Load + clean", f"{one('SELECT COUNT(*) FROM data_issues')} problems fixed"),
        ("SQLite database", f"{one('SELECT COUNT(*) FROM comments'):,} comments, 7 tables"),
        ("openFDA API", f"{one('SELECT COUNT(*) FROM openfda_reactions')} reactions for 3 ingredients"),
        ("Local LLM", f"{one('SELECT COUNT(*) FROM llm_cache'):,} unique texts labelled"),
        ("This report", f"{one('SELECT SUM(side_effect_flag) FROM classifications')} comments to review"),
    ]
    boxes = '<span class="arrow">→</span>'.join(
        f'<div class="step"><b>{name}</b><small>{escape(detail)}</small></div>' for name, detail in steps)
    return f"""<div class="flow">{boxes}</div>
    <p class="note">How it works: <code>python main.py data/delivery_X</code> runs all steps for one folder.
    New and edited comments go to the LLM; everything else is reused.</p>"""


def _matrix(pairs, labels, title):
    """Confusion matrix as an HTML table. pairs = [(team_label, pipeline_label), ...].
    Rows = what the team said, columns = what our pipeline said. The diagonal is agreement."""
    count = {}
    for team, ours in pairs:
        count[(team, ours)] = count.get((team, ours), 0) + 1
    top = max(count.values())
    head = "".join(f"<th>{escape(l)}</th>" for l in labels)
    body = ""
    for t in labels:
        cells = ""
        for o in labels:
            n = count.get((t, o), 0)
            color = "37,125,224" if t == o else "236,70,71"   # blue = agree, red = disagree
            style = f'background:rgba({color},{0.15 + 0.6 * n / top:.2f})' if n else ""
            cells += f'<td class="mc" style="{style}">{n or ""}</td>'
        body += f"<tr><th>{escape(t)}</th>{cells}</tr>"
    return (f'<div class="matrix"><h3 class="sub">{title}</h3><table><tr><th class="corner">team ↓ / pipeline →</th>'
            f'{head}</tr>{body}</table></div>')


def _accuracy_section(con, sample_path=Path("labelled_sample.csv")):
    """Bonus A in the report: our labels vs. the team's 20 hand-labelled comments."""
    if not sample_path.exists():
        return ""
    with open(sample_path, newline="", encoding="utf-8-sig") as f:
        gold = list(csv.DictReader(f))
    pairs = []
    for g in gold:
        r = con.execute("SELECT topic, sentiment, side_effect_flag FROM classifications WHERE comment_id = ?",
                        (g["comment_id"],)).fetchone()
        if r:
            pairs.append((g, {"topic": r["topic"], "sentiment": r["sentiment"],
                              "side_effect_flag": "true" if r["side_effect_flag"] else "false"}))
    if not pairs:
        return ""
    agree = {f: sum(g[f] == o[f] for g, o in pairs) for f in ("side_effect_flag", "sentiment", "topic")}
    missed = sum(g["side_effect_flag"] == "true" and o["side_effect_flag"] == "false" for g, o in pairs)
    n = len(pairs)
    tiles = "".join(f'<div class="tile"><div class="big">{agree[f]}/{n}</div>{f.replace("_", " ")} agree</div>'
                    for f in agree)
    tiles += f'<div class="tile"><div class="big">{missed}</div>missed side effects</div>'
    topics = ["effect", "side_effect", "price_availability", "usage_question", "other", "spam"]
    return f"""
    <h2>6. Checking the AI against the team's labels</h2>
    <p class="note">The team hand-labelled {n} comments (labelled_sample.csv). Blue cells on the diagonal =
    the pipeline agrees with the team; red cells = it disagrees. The most important number is the last tile.</p>
    <div class="tiles">{tiles}</div>
    <div class="matrices">
      {_matrix([(g["side_effect_flag"], o["side_effect_flag"]) for g, o in pairs], ["true", "false"], "Side-effect flag")}
      {_matrix([(g["sentiment"], o["sentiment"]) for g, o in pairs], ["positive", "neutral", "negative"], "Sentiment")}
    </div>
    {_matrix([(g["topic"], o["topic"]) for g, o in pairs], topics, "Topic")}
    <p class="note">Where it goes wrong: questions about the ad or music are read as usage questions,
    "nice video" as a product effect, and one "did nothing on my elbows" as a side effect
    (a false alarm, which the side-effect rule allows). Details: output/evaluation.md.</p>"""


FDA_TAG = ' <b class="fdatag" title="also in the openFDA top 10">FDA</b>'


def _monthly_section(con):
    """Column chart: comments per month, the side-effect part highlighted."""
    data = _rows(con, """
        SELECT substr(c.created_at, 1, 7) AS month, COUNT(*) AS total,
               SUM(k.side_effect_flag) AS flagged
        FROM comments c JOIN classifications k ON k.comment_id = c.comment_id
        WHERE c.created_at IS NOT NULL GROUP BY month ORDER BY month""")
    if not data:
        return ""
    top = max(r["total"] for r in data)
    cols = "".join(
        f'<div class="col" title="{r["month"]}: {r["total"]} comments, {r["flagged"]} possible side effects">'
        f'<div class="colbar" style="height:{100 * r["total"] / top:.1f}%">'
        f'<span style="flex:{r["total"] - r["flagged"]};background:#84b9f3"></span>'
        f'<span style="flex:{r["flagged"]};background:#f47230"></span></div>'
        f'<small>{datetime.strptime(r["month"], "%Y-%m"):%b %y}</small></div>'
        for r in data)
    trs = "".join(f'<tr><td>{r["month"]}</td><td>{r["total"]}</td><td>{r["flagged"]}</td>'
                  f'<td>{100 * r["flagged"] / r["total"]:.0f}%</td></tr>' for r in data)
    busiest = max(data, key=lambda r: r["total"])
    return f"""
    <h2>Comments over time</h2>
    <p class="note">Comments per month (by the date the comment was written). Orange = possible side effect.
    Busiest month: <b>{datetime.strptime(busiest["month"], "%Y-%m"):%B %Y}</b> with {busiest["total"]} comments.</p>
    {_legend([("other comments", "#84b9f3"), ("possible side effect", "#f47230")])}
    <div class="cols">{cols}</div>
    <details><summary>Show as table</summary><table><tr><th>Month</th><th>Comments</th>
    <th>Possible side effects</th><th>Share</th></tr>{trs}</table></details>"""


def _sentiment_section(con):
    data = _rows(con, """
        SELECT p.product_name, ca.campaign_id, ca.campaign_name,
               SUM(CASE WHEN k.sentiment = 'positive' THEN 1 ELSE 0 END) AS positive,
               SUM(CASE WHEN k.sentiment = 'neutral' THEN 1 ELSE 0 END)  AS neutral,
               SUM(CASE WHEN k.sentiment = 'negative' THEN 1 ELSE 0 END) AS negative,
               COUNT(*) AS total
        FROM classifications k
        JOIN comments  c  ON c.comment_id = k.comment_id
        JOIN posts     po ON po.post_id = c.post_id
        JOIN campaigns ca ON ca.campaign_id = po.campaign_id
        JOIN products  p  ON p.product_id = ca.product_id
        WHERE k.topic != 'spam' AND c.comment_text != ''
        GROUP BY ca.campaign_id, p.product_id ORDER BY p.product_id, ca.start_date""")
    bars, table = [], []
    for r in data:
        segs = "".join(
            f'<span class="seg" style="width:{100 * r[s] / r["total"]:.1f}%;background:{COLORS[s]}" '
            f'title="{s}: {r[s]} of {r["total"]} ({100 * r[s] / r["total"]:.0f}%)"></span>'
            for s in ("positive", "neutral", "negative") if r[s])
        bars.append(f'<div class="barrow"><div class="lbl">{escape(r["campaign_name"])}'
                    f'<small>{escape(r["product_name"])} · {r["campaign_id"]}</small></div>'
                    f'<div class="bar">{segs}</div><div class="n">{r["total"]}</div></div>')
        table.append(f'<tr><td>{r["campaign_id"]}</td><td>{escape(r["campaign_name"])}</td>'
                     f'<td>{escape(r["product_name"])}</td><td>{r["positive"]}</td><td>{r["neutral"]}</td>'
                     f'<td>{r["negative"]}</td><td>{r["total"]}</td>'
                     f'<td>{100 * r["positive"] / r["total"]:.0f}% / {100 * r["negative"] / r["total"]:.0f}%</td></tr>')
    legend = "".join(f'<span class="key"><i style="background:{c}"></i>{s}</span>' for s, c in COLORS.items())
    return f"""
    <h2>1. Sentiment per campaign</h2>
    <p class="note">Share of positive / neutral / negative comments. Spam and empty comments are left out.
    Comments on posts that do not exist cannot be linked to a campaign (see section 3).</p>
    <div class="legend">{legend}</div>
    {''.join(bars)}
    <details><summary>Show as table</summary><table>
    <tr><th>ID</th><th>Campaign</th><th>Product</th><th>Positive</th><th>Neutral</th><th>Negative</th>
    <th>Total</th><th>% pos / % neg</th></tr>{''.join(table)}</table></details>"""


def _side_effect_section(con):
    products = _rows(con, """
        SELECT p.product_id, p.product_name, p.active_ingredient, p.ingredient_name,
               COUNT(k.comment_id) AS comments,
               COALESCE(SUM(k.side_effect_flag), 0) AS flagged
        FROM products p
        LEFT JOIN campaigns ca ON ca.product_id = p.product_id
        LEFT JOIN posts po ON po.campaign_id = ca.campaign_id
        LEFT JOIN comments c ON c.post_id = po.post_id
        LEFT JOIN classifications k ON k.comment_id = c.comment_id
        GROUP BY p.product_id ORDER BY p.product_id""")
    orphan_flagged = con.execute("""
        SELECT COUNT(*) FROM comments c JOIN classifications k ON k.comment_id = c.comment_id
        WHERE c.post_id IS NULL AND k.side_effect_flag = 1""").fetchone()[0]
    top_share = max(100 * p["flagged"] / p["comments"] for p in products if p["comments"])
    rate_bars = "".join(
        f'<div class="barrow"><div class="lbl">{escape(p["product_name"])}</div>'
        f'<div class="bar"><span class="seg solo" style="width:{100 * (100 * p["flagged"] / p["comments"]) / top_share:.1f}%;'
        f'background:#f47230" title="{p["flagged"]} of {p["comments"]} comments"></span></div>'
        f'<div class="n wide">{100 * p["flagged"] / p["comments"]:.1f}% ({p["flagged"]})</div></div>'
        for p in products if p["comments"])
    cards = []
    for p in products:
        reactions = _rows(con, "SELECT rank, reaction, report_count FROM openfda_reactions "
                               "WHERE ingredient_name = ? ORDER BY rank", (p["ingredient_name"],))
        fda_names = {r["reaction"].lower() for r in reactions}
        # Symptoms people mention in this product's flagged comments
        mentioned = {}
        for (text,) in con.execute("""
                SELECT c.comment_text FROM comments c
                JOIN classifications k ON k.comment_id = c.comment_id
                JOIN posts po ON po.post_id = c.post_id
                JOIN campaigns ca ON ca.campaign_id = po.campaign_id
                WHERE ca.product_id = ? AND k.side_effect_flag = 1""", (p["product_id"],)):
            for name in symptoms_in(text):
                mentioned[name] = mentioned.get(name, 0) + 1
        top_sym = sorted(mentioned.items(), key=lambda kv: -kv[1])[:8]
        most = top_sym[0][1] if top_sym else 1
        sym_bars = "".join(
            f'<div class="mini"><span class="ml">{escape(name)}'
            f'{FDA_TAG if name.split(" ")[0].lower() in fda_names else ""}'
            f'</span><span class="mb"><i style="width:{100 * n / most:.0f}%;background:#f47230"></i></span>'
            f'<span class="mn">{n}</span></div>' for name, n in top_sym) or "<p class='muted'>none</p>"
        top_fda = reactions[0]["report_count"] if reactions else 1
        fda = "".join(
            f'<div class="mini"><span class="ml">{escape(r["reaction"])}</span>'
            f'<span class="mb"><i style="width:{100 * r["report_count"] / top_fda:.0f}%;background:#257de0"></i></span>'
            f'<span class="mn">{r["report_count"]:,}</span></div>'
            for r in reactions) or "<p class='muted'>openFDA not reached yet</p>"
        share = 100 * p["flagged"] / p["comments"] if p["comments"] else 0
        cards.append(f"""
        <div class="card">
          <h3>{escape(p['product_name'])}</h3>
          <div class="muted">{escape(p['active_ingredient'])}</div>
          <div class="big">{p['flagged']}</div>
          <div>side-effect comments <span class="muted">({share:.1f}% of {p['comments']} comments)</span></div>
          <div class="twocol">
            <div><h4>What people mention (comments)</h4>{sym_bars}</div>
            <div><h4>openFDA top 10 for <i>{escape(p['ingredient_name'])}</i> (reports)</h4>{fda}</div>
          </div>
        </div>""")
    return f"""
    <h2>2. Side-effect comments per product vs. openFDA</h2>
    <p class="note">In each card: how many comments the pipeline flagged as a possible side effect,
    and below it the reactions most often reported to the US FDA for the same active ingredient
    (number of reports). Orange bars: the symptoms people mention in this product's flagged comments
    (grouped by keywords, a comment can name several); a <b class="fdatag">FDA</b> tag means the same
    symptom is also in openFDA's top 10. Plus <b>{orphan_flagged}</b> flagged comments whose post is unknown,
    so their product cannot be determined (they are in the review list).</p>
    <h3 class="sub">Share of comments flagged as a possible side effect (longest bar = highest share)</h3>
    {rate_bars}
    <div class="cards">{''.join(cards)}</div>"""


def _review_section(con):
    rows = _rows(con, """
        SELECT c.comment_id, c.comment_text, c.created_at, c.edited_at, c.orphan_post_id,
               k.reason, k.source, po.post_id, po.platform, po.published_at,
               ca.campaign_name, p.product_name
        FROM classifications k
        JOIN comments c ON c.comment_id = k.comment_id
        LEFT JOIN posts po ON po.post_id = c.post_id
        LEFT JOIN campaigns ca ON ca.campaign_id = po.campaign_id
        LEFT JOIN products p ON p.product_id = ca.product_id
        WHERE k.side_effect_flag = 1
        ORDER BY p.product_name IS NULL DESC, p.product_name, c.created_at DESC""")
    # Priority helps the reviewer start with the clearest cases. Nothing is hidden:
    # "high" = a symptom word was found in the text, "check" = only the LLM flagged it
    # (the small model often flags the product's own purpose, e.g. "Sodbrennen weg").
    for r in rows:
        r["priority"] = "high" if safety_net_hit(r["comment_text"]) else "check"
    rows.sort(key=lambda r: (r["post_id"] is not None, r["priority"] != "high"))
    high = sum(r["priority"] == "high" for r in rows)
    net = sum(r["source"] == "llm+safety_net" for r in rows)
    prio_bar = (_legend([("high: symptom word found", "#ec4647"), ("check: only the LLM flagged it", "#bdbdbd")])
                + '<div class="barrow"><div class="lbl">Review priority</div>'
                + _stacked_bar([("high", high, "#ec4647"), ("check", len(rows) - high, "#bdbdbd")], len(rows))
                + f'<div class="n">{len(rows)}</div></div>')
    body = []
    for r in rows:
        if r["post_id"]:
            post = f'{r["post_id"]}<br><small>{escape(r["platform"])}, {r["published_at"][:10]}</small>'
        else:
            post = f'<span class="warn">unknown post {escape(r["orphan_post_id"] or "")}</span>'
        src = {"llm": "LLM", "llm+safety_net": "Safety net", "fallback": "Fail-safe"}.get(r["source"], r["source"])
        edited = '<br><span class="tag">edited</span>' if r["edited_at"] else ""
        prio = ('<span class="prio high">high</span>' if r["priority"] == "high"
                else '<span class="prio">check</span>')
        body.append(f'<tr><td>{prio}</td><td>{r["comment_id"]}{edited}</td><td>{escape(r["comment_text"])}</td>'
                    f'<td>{escape(r["reason"] or "")}<br><span class="tag">{src}</span></td>'
                    f'<td>{post}</td><td>{escape(r["campaign_name"] or "–")}</td>'
                    f'<td>{escape(r["product_name"] or "unknown")}</td></tr>')
    return f"""
    <h2>3. Needs human review ({len(rows)} comments)</h2>
    <p class="note">Every comment that might describe a side effect. Rule: a false alarm is fine,
    a missed side effect is not. "Safety net" = the LLM said no, but a symptom word was found, so
    we flag it anyway. Comments on unknown posts are listed first, then by priority:
    <b>high</b> ({high}) = a symptom word was also found in the text; <b>check</b> ({len(rows) - high}) = only the
    LLM flagged it, these are often false alarms (e.g. the heartburn the product treats), but a human should decide.</p>
    {prio_bar}
    <p class="note">{net} of the flagged comments were added by the keyword safety net after the LLM said no.</p>
    <input id="q" placeholder="Filter (e.g. Dermolyx, schwindel, PO9...)" oninput="filterRows()">
    <table id="review"><tr><th>Priority</th><th>Comment</th><th>Text</th><th>Why flagged</th><th>Post</th>
    <th>Campaign</th><th>Product</th></tr>{''.join(body)}</table>"""


def _overview(con):
    one = lambda sql: con.execute(sql).fetchone()[0]
    stats = [
        ("Comments", one("SELECT COUNT(*) FROM comments")),
        ("Classified", one("SELECT COUNT(*) FROM classifications")),
        ("Need review", one("SELECT COUNT(*) FROM classifications WHERE side_effect_flag = 1")),
        ("Spam", one("SELECT COUNT(*) FROM classifications WHERE topic = 'spam'")),
        ("On unknown posts", one("SELECT COUNT(*) FROM comments WHERE post_id IS NULL")),
    ]
    tiles = "".join(f'<div class="tile"><div class="big">{v:,}</div>{k}</div>' for k, v in stats)
    topics = _rows(con, """
        SELECT COALESCE(p.product_name, 'unknown post') AS product,
               SUM(CASE WHEN k.topic = 'effect' THEN 1 ELSE 0 END) AS effect, SUM(CASE WHEN k.topic = 'side_effect' THEN 1 ELSE 0 END) AS side_effect,
               SUM(CASE WHEN k.topic = 'price_availability' THEN 1 ELSE 0 END) AS price, SUM(CASE WHEN k.topic = 'usage_question' THEN 1 ELSE 0 END) AS usage,
               SUM(CASE WHEN k.topic = 'other' THEN 1 ELSE 0 END) AS other, SUM(CASE WHEN k.topic = 'spam' THEN 1 ELSE 0 END) AS spam, COUNT(*) AS total
        FROM classifications k JOIN comments c ON c.comment_id = k.comment_id
        LEFT JOIN posts po ON po.post_id = c.post_id
        LEFT JOIN campaigns ca ON ca.campaign_id = po.campaign_id
        LEFT JOIN products p ON p.product_id = ca.product_id
        GROUP BY p.product_id, p.product_name ORDER BY p.product_id IS NULL, p.product_id""")
    keys = [("effect", "effect"), ("side effect", "side_effect"), ("price / availability", "price"),
            ("usage question", "usage"), ("other", "other"), ("spam", "spam")]
    colors = list(TOPIC_COLORS.values())
    bars = "".join(
        f'<div class="barrow"><div class="lbl">{escape(t["product"])}</div>'
        + _stacked_bar([(label, t[k], colors[i]) for i, (label, k) in enumerate(keys)], t["total"])
        + f'<div class="n">{t["total"]}</div></div>' for t in topics)
    trs = "".join(f'<tr><td>{escape(t["product"])}</td><td>{t["effect"]}</td><td>{t["side_effect"]}</td>'
                  f'<td>{t["price"]}</td><td>{t["usage"]}</td><td>{t["other"]}</td><td>{t["spam"]}</td>'
                  f'<td>{t["total"]}</td></tr>' for t in topics)
    return f"""<div class="tiles">{tiles}</div>
    <h2>What people talk about (topics per product)</h2>
    <p class="note">Share of each topic in the comments about a product. Hover a segment for the numbers.</p>
    {_legend([(label, colors[i]) for i, (label, _) in enumerate(keys)])}
    {bars}
    <details><summary>Show as table</summary><table><tr><th>Product</th><th>Effect</th><th>Side effect</th><th>Price / availability</th>
    <th>Usage question</th><th>Other</th><th>Spam</th><th>Total</th></tr>{trs}</table></details>"""


def _issue_group(issue, action):
    """Short name for a kind of data problem, so similar rows are counted together."""
    if issue.startswith("post ") and issue.endswith("does not exist"):
        return "comment points to a post that does not exist", action
    if issue.startswith("empty text"):
        return "empty text (blank, NULL, n/a)", action
    if issue.startswith("platform written as"):
        return ("platform name written differently (FB, IG, Insta, tiktok, YT, ...)",
                "mapped to Facebook / Instagram / TikTok / YouTube")
    if issue.startswith("impressions") and issue.endswith("uses thousands dot"):
        return "impressions use a thousands dot (e.g. 86.073)", action
    if issue == "older version of an already edited comment":
        return "older version of an already edited comment (re-running delivery_1 after delivery_2)", action
    return issue, action


def _quality_section(con):
    # Group the logged problems into kinds (e.g. all "post PO9xxx does not exist" rows
    # become one line). Done in Python, which keeps the SQL the same for SQLite and PostgreSQL.
    groups = {}
    for r in _rows(con, "SELECT table_name, issue, action, delivery FROM data_issues ORDER BY id"):
        issue, action = _issue_group(r["issue"], r["action"])
        g = groups.setdefault((r["table_name"], issue), {"table_name": r["table_name"], "issue": issue,
                                                         "action": action, "n": 0, "deliveries": set()})
        g["n"] += 1
        g["deliveries"].add(r["delivery"])
    issues = sorted(groups.values(), key=lambda g: (g["table_name"], -g["n"]))
    for g in issues:
        g["deliveries"] = ",".join(sorted(g["deliveries"]))
    runs = _rows(con, "SELECT * FROM pipeline_runs ORDER BY id")
    per_delivery = _rows(con, """
        SELECT d.delivery,
               (SELECT COUNT(*) FROM comments WHERE first_delivery = d.delivery) AS first_seen,
               (SELECT COUNT(*) FROM comments WHERE last_delivery = d.delivery
                  AND first_delivery != d.delivery AND edited_at IS NOT NULL) AS edited
        FROM (SELECT DISTINCT delivery FROM pipeline_runs) d ORDER BY d.delivery""")
    drs = "".join(f'<tr><td>{d["delivery"]}</td><td>{d["first_seen"]}</td><td>{d["edited"]}</td></tr>'
                  for d in per_delivery)
    # Delivery comparison: what happened to every comment row of each file
    first_rows = {r["delivery"]: r["comments_in"] for r in reversed(runs)}  # first run per delivery
    parts_colors = [("duplicate rows in the file (removed)", "#bdbdbd"), ("new comments", "#257de0"),
                    ("edited comments (updated + labelled again)", "#f47230"),
                    ("already known, unchanged (skipped)", "#84b9f3")]
    comp = ""
    for d in per_delivery:
        dups = con.execute("""SELECT COUNT(*) FROM data_issues WHERE delivery = ? AND table_name = 'comments'
                              AND issue IN ('exact duplicate row', 'same id twice with different content')""",
                           (d["delivery"],)).fetchone()[0]
        rows_in = first_rows.get(d["delivery"], 0)
        unchanged = max(rows_in - dups - d["first_seen"] - d["edited"], 0)
        values = [dups, d["first_seen"], d["edited"], unchanged]
        comp += (f'<div class="barrow"><div class="lbl">{d["delivery"]}<small>{rows_in:,} rows in comments.csv</small></div>'
                 + _stacked_bar([(l, v, c) for (l, c), v in zip(parts_colors, values)], rows_in) + '</div>'
                 + f'<p class="note small">{d["delivery"]}: {values[0]} duplicate rows · {values[1]:,} new · '
                 f'{values[2]} edited · {values[3]} unchanged</p>')
    db_dups = con.execute("SELECT COUNT(*) - COUNT(DISTINCT comment_id) FROM comments").fetchone()[0]
    # Cleaning summary: one bar per kind of problem
    top_issue = max((i["n"] for i in issues), default=1)
    issue_bars = "".join(
        f'<div class="barrow"><div class="lbl wide">{escape(i["issue"])}<small>{i["table_name"]}</small></div>'
        f'<div class="bar"><span class="seg solo" style="width:{100 * i["n"] / top_issue:.1f}%;background:#00b894" '
        f'title="{escape(i["action"])}"></span></div><div class="n">{i["n"]}</div></div>'
        for i in sorted(issues, key=lambda i: -i["n"]))
    trs = "".join(f'<tr><td>{i["table_name"]}</td><td>{escape(i["issue"])}</td><td>{escape(i["action"])}</td>'
                  f'<td>{i["n"]}</td><td>{i["deliveries"]}</td></tr>' for i in issues)
    rrs = "".join(f'<tr><td>{r["started_at"].replace("T", " ")}</td><td>{r["delivery"]}</td><td>{r["comments_in"]}</td>'
                  f'<td>{r["new_comments"]}</td><td>{r["changed_comments"]}</td><td>{r["llm_calls"] if r["llm_calls"] is not None else "interrupted"}</td></tr>'
                  for r in runs)
    return f"""
    <h2>4. Data quality: what we found and fixed</h2>
    <p class="note">Number of records per problem, over both deliveries. Hover a bar to see what we did;
    the table has the details.</p>
    {issue_bars}
    <details><summary>Show as table</summary><table><tr><th>Table</th><th>Problem</th><th>What we did</th><th>Count</th><th>Delivery</th></tr>{trs}</table></details>
    <h2>5. Delivery 1 vs. delivery 2</h2>
    <p class="note">What happened to every comment row in each export file. Only the blue and orange
    parts are sent to the LLM.</p>
    {_legend(parts_colors)}
    {comp}
    <div class="tiles"><div class="tile"><div class="big">{db_dups}</div>duplicate comments in the database
    after both deliveries (and after running each delivery twice)</div></div>
    <h3 class="sub">Per delivery and run log</h3>
    <table><tr><th>Delivery</th><th>Comments first seen in it</th><th>Edited comments it updated</th></tr>{drs}</table>
    <p class="note">Every run is logged below. The LLM is only called for new or changed comment texts, and
    only once per unique text, so running a delivery again costs 0 LLM calls. An interrupted run simply
    continues where it stopped the next time it is started.</p>
    <table><tr><th>Started</th><th>Delivery</th><th>Comment rows</th><th>New</th><th>Changed</th>
    <th>LLM calls</th></tr>{rrs}</table>"""


CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#191919;max-width:1150px;
     margin:0 auto;padding:24px;line-height:1.45}
h1{margin-bottom:0} h2{margin-top:40px;border-bottom:1px solid #e5e5e5;padding-bottom:6px}
.muted,.note,small{color:#666} small{display:block}
table{border-collapse:collapse;width:100%;font-size:14px;margin-top:8px}
th,td{border-bottom:1px solid #eee;padding:6px 8px;text-align:left;vertical-align:top} th{background:#fafafa}
.tiles,.cards{display:flex;gap:12px;flex-wrap:wrap}
.tile{flex:1;min-width:140px;border:1px solid #e5e5e5;border-radius:8px;padding:12px}
.card{flex:1;min-width:280px;border:1px solid #e5e5e5;border-radius:8px;padding:16px}
.card h3{margin:0} .card h4{margin:14px 0 4px;font-size:14px}
.big{font-size:32px;font-weight:600}
.fda{margin:0;padding-left:22px;font-size:14px} .fda .muted{float:right}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;margin:8px 0;font-size:14px} .key i{display:inline-block;width:12px;height:12px;
     border-radius:3px;margin-right:6px;vertical-align:-1px}
.barrow{display:flex;align-items:center;gap:10px;margin:6px 0}
.lbl{width:230px;font-size:14px} .n{width:40px;font-size:13px;color:#666}
.bar{flex:1;display:flex;gap:2px;height:22px}
.seg{height:100%} .seg:first-child{border-radius:4px 0 0 4px} .seg:last-child{border-radius:0 4px 4px 0}
.seg:hover{opacity:.8}
.warn{color:#b3261e;font-weight:600} .tag{font-size:11px;background:#eef3fb;color:#1757ac;border-radius:4px;padding:1px 6px}
.prio{font-size:11px;border-radius:4px;padding:1px 6px;background:#eee;color:#444}
.prio.high{background:#fde8e8;color:#b3261e;font-weight:600}
#q{width:100%;padding:8px;font-size:14px;margin:8px 0;border:1px solid #ccc;border-radius:6px}
details{margin-top:8px}
.flow{display:flex;flex-wrap:wrap;align-items:stretch;gap:6px;margin:18px 0 6px}
.step{flex:1;min-width:120px;border:1px solid #cfe0f6;background:#f3f8fe;border-radius:8px;padding:10px}
.step b{display:block;font-size:14px} .step small{font-size:12px}
.arrow{align-self:center;color:#888;font-size:20px}
code{background:#f3f3f3;padding:1px 5px;border-radius:4px;font-size:13px}
.twocol{display:grid;grid-template-columns:1fr;gap:6px}
.mini{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,1fr) 52px;gap:6px;align-items:center;font-size:13px;margin:3px 0}
.mb{background:#f1f1f1;border-radius:3px;height:10px;display:block} .mb i{display:block;height:100%;border-radius:3px}
.mn{text-align:right;color:#666}
.fdatag{font-size:10px;background:#eef3fb;color:#1757ac;border-radius:3px;padding:0 4px;font-weight:600}
.lbl.wide{width:330px}
.note.small{font-size:13px;margin:0 0 10px}
.matrices{display:flex;flex-wrap:wrap;gap:24px}
.matrix{min-width:0} .matrix table{width:auto} .mc{text-align:center;min-width:44px;font-weight:600}
.corner{font-weight:400;color:#666;font-size:12px}
.sub{font-size:15px;margin:18px 0 4px}
.key{white-space:nowrap}
.cards{margin-top:16px}
.n.wide{width:90px}
.seg.solo{border-radius:4px}
.cols{display:flex;align-items:flex-end;gap:4px;height:220px;margin:10px 0 28px;border-bottom:1px solid #ccc}
.col{flex:1;height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;position:relative}
.colbar{width:100%;max-width:46px;display:flex;flex-direction:column-reverse;gap:2px;border-radius:4px 4px 0 0;overflow:hidden}
.colbar span{display:block;min-height:0}
.col small{position:absolute;bottom:-22px;font-size:11px;white-space:nowrap}
.col:hover .colbar{opacity:.8}
@media(max-width:700px){.col small{font-size:9px;transform:rotate(-45deg)}.cols{margin-bottom:40px}body{padding:14px}.barrow{flex-wrap:wrap;gap:4px 10px}.lbl{width:100%}
  table{display:block;overflow-x:auto;font-size:13px}th,td{padding:5px}}
"""

JS = """
function filterRows(){
  const q = document.getElementById('q').value.toLowerCase();
  document.querySelectorAll('#review tr').forEach((tr, i) => {
    if (i > 0) tr.style.display = tr.innerText.toLowerCase().includes(q) ? '' : 'none';
  });
}
"""


def build_report(con, path=REPORT_PATH):
    deliveries = ", ".join(r[0] for r in con.execute(
        "SELECT DISTINCT delivery FROM pipeline_runs ORDER BY delivery"))
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Halvoria Pharma – Campaign Comment Insights</title><style>{CSS}</style></head>
<body>
<h1>Campaign Comment Insights</h1>
<p class="muted">Halvoria Pharma (fictional) · Calmeryn Night, Gastrelle, Dermolyx ·
deliveries processed: {escape(deliveries)} · generated {datetime.now():%Y-%m-%d %H:%M}</p>
{_pipeline_diagram(con)}
{_overview(con)}
{_monthly_section(con)}
{_sentiment_section(con)}
{_side_effect_section(con)}
{_review_section(con)}
{_quality_section(con)}
{_accuracy_section(con)}
<script>{JS}</script>
</body></html>"""
    Path(path).write_text(html, encoding="utf-8")
    return path
