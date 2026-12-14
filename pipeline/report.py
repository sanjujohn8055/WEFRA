"""Build the web report: one self-contained HTML file, output/report.html.

No web server or extra package is needed: open the file in any browser.
All numbers come from SQL queries on the database, so the report is always
in sync with the latest pipeline run.
"""
from datetime import datetime
from html import escape
from pathlib import Path

from .classify import safety_net_hit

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


def _monthly_section(con):
    """Column chart: comments per month, the side-effect part highlighted."""
    data = _rows(con, """
        SELECT substr(c.created_at, 1, 7) AS month, COUNT(*) AS total,
               SUM(k.side_effect_flag) AS flagged
        FROM comments c JOIN classifications k ON k.comment_id = c.comment_id
        WHERE c.created_at IS NOT NULL GROUP BY month ORDER BY month""")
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
               SUM(k.sentiment = 'positive') AS positive,
               SUM(k.sentiment = 'neutral')  AS neutral,
               SUM(k.sentiment = 'negative') AS negative,
               COUNT(*) AS total
        FROM classifications k
        JOIN comments  c  ON c.comment_id = k.comment_id
        JOIN posts     po ON po.post_id = c.post_id
        JOIN campaigns ca ON ca.campaign_id = po.campaign_id
        JOIN products  p  ON p.product_id = ca.product_id
        WHERE k.topic != 'spam' AND c.comment_text != ''
        GROUP BY ca.campaign_id ORDER BY p.product_id, ca.start_date""")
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
        fda = "".join(f'<li>{escape(r["reaction"])} <span class="muted">{r["report_count"]:,}</span></li>'
                      for r in reactions) or "<li class='muted'>openFDA not reached yet</li>"
        share = 100 * p["flagged"] / p["comments"] if p["comments"] else 0
        cards.append(f"""
        <div class="card">
          <h3>{escape(p['product_name'])}</h3>
          <div class="muted">{escape(p['active_ingredient'])}</div>
          <div class="big">{p['flagged']}</div>
          <div>side-effect comments <span class="muted">({share:.1f}% of {p['comments']} comments)</span></div>
          <h4>openFDA: most reported reactions for <i>{escape(p['ingredient_name'])}</i></h4>
          <ol class="fda">{fda}</ol>
        </div>""")
    return f"""
    <h2>2. Side-effect comments per product vs. openFDA</h2>
    <p class="note">In each card: how many comments the pipeline flagged as a possible side effect,
    and below it the reactions most often reported to the US FDA for the same active ingredient
    (number of reports). Plus <b>{orphan_flagged}</b> flagged comments whose post is unknown,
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
               SUM(k.topic='effect') AS effect, SUM(k.topic='side_effect') AS side_effect,
               SUM(k.topic='price_availability') AS price, SUM(k.topic='usage_question') AS usage,
               SUM(k.topic='other') AS other, SUM(k.topic='spam') AS spam, COUNT(*) AS total
        FROM classifications k JOIN comments c ON c.comment_id = k.comment_id
        LEFT JOIN posts po ON po.post_id = c.post_id
        LEFT JOIN campaigns ca ON ca.campaign_id = po.campaign_id
        LEFT JOIN products p ON p.product_id = ca.product_id
        GROUP BY 1 ORDER BY p.product_id IS NULL, p.product_id""")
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


def _quality_section(con):
    issues = _rows(con, """
        SELECT table_name,
               CASE WHEN issue LIKE 'post %does not exist' THEN 'comment points to a post that does not exist'
                    WHEN issue LIKE 'empty text%' THEN 'empty text (blank, NULL, n/a)'
                    WHEN issue LIKE 'platform written as%' THEN 'platform name written differently (FB, IG, Insta, tiktok, YT, ...)'
                    WHEN issue LIKE 'impressions % uses thousands dot' THEN 'impressions use a thousands dot (e.g. 86.073)'
                    ELSE issue END AS issue,
               CASE WHEN issue LIKE 'platform written as%' THEN 'mapped to Facebook / Instagram / TikTok / YouTube'
                    ELSE MIN(action) END AS action, COUNT(*) AS n, GROUP_CONCAT(DISTINCT delivery) AS deliveries
        FROM data_issues GROUP BY 1, 2 ORDER BY 1, 4 DESC""")
    runs = _rows(con, "SELECT * FROM pipeline_runs ORDER BY id")
    per_delivery = _rows(con, """
        SELECT d.delivery,
               (SELECT COUNT(*) FROM comments WHERE first_delivery = d.delivery) AS first_seen,
               (SELECT COUNT(*) FROM comments WHERE last_delivery = d.delivery
                  AND first_delivery != d.delivery AND edited_at IS NOT NULL) AS edited
        FROM (SELECT DISTINCT delivery FROM pipeline_runs) d ORDER BY d.delivery""")
    drs = "".join(f'<tr><td>{d["delivery"]}</td><td>{d["first_seen"]}</td><td>{d["edited"]}</td></tr>'
                  for d in per_delivery)
    trs = "".join(f'<tr><td>{i["table_name"]}</td><td>{escape(i["issue"])}</td><td>{escape(i["action"])}</td>'
                  f'<td>{i["n"]}</td><td>{i["deliveries"]}</td></tr>' for i in issues)
    rrs = "".join(f'<tr><td>{r["started_at"].replace("T", " ")}</td><td>{r["delivery"]}</td><td>{r["comments_in"]}</td>'
                  f'<td>{r["new_comments"]}</td><td>{r["changed_comments"]}</td><td>{r["llm_calls"] if r["llm_calls"] is not None else "interrupted"}</td></tr>'
                  for r in runs)
    return f"""
    <h2>4. Data quality: what we found and fixed</h2>
    <table><tr><th>Table</th><th>Problem</th><th>What we did</th><th>Count</th><th>Delivery</th></tr>{trs}</table>
    <h2>5. Deliveries and pipeline runs</h2>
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
{_overview(con)}
{_monthly_section(con)}
{_sentiment_section(con)}
{_side_effect_section(con)}
{_review_section(con)}
{_quality_section(con)}
<script>{JS}</script>
</body></html>"""
    Path(path).write_text(html, encoding="utf-8")
    return path
