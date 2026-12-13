"""Export the final labels to output/classified_comments.csv (columns fixed by the brief)."""
import csv
from pathlib import Path

CSV_PATH = Path("output") / "classified_comments.csv"


def export_csv(con, path=CSV_PATH):
    rows = con.execute(
        """SELECT comment_id, topic, sentiment, side_effect_flag, reason
           FROM classifications ORDER BY comment_id""").fetchall()
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["comment_id", "topic", "sentiment", "side_effect_flag", "reason"])
        for r in rows:
            w.writerow([r["comment_id"], r["topic"], r["sentiment"],
                        "true" if r["side_effect_flag"] else "false", r["reason"]])
    return len(rows)
