"""Bonus A: compare the pipeline's labels with the team's labelled_sample.csv.

    python evaluate.py

Run it after main.py has classified delivery_1. Writes output/evaluation.md.
"""
import csv
from pathlib import Path

from pipeline.db import connect

FIELDS = ["topic", "sentiment", "side_effect_flag"]


def main():
    con = connect()
    with open("labelled_sample.csv", newline="", encoding="utf-8-sig") as f:
        gold = list(csv.DictReader(f))

    agree = {field: 0 for field in FIELDS}
    mismatches = []
    missed_side_effects = 0
    for g in gold:
        row = con.execute("SELECT topic, sentiment, side_effect_flag, reason, source "
                          "FROM classifications WHERE comment_id = ?", (g["comment_id"],)).fetchone()
        if row is None:
            print(f"{g['comment_id']} is not classified yet - run main.py first")
            return
        ours = {"topic": row["topic"], "sentiment": row["sentiment"],
                "side_effect_flag": "true" if row["side_effect_flag"] else "false"}
        for field in FIELDS:
            if ours[field] == g[field]:
                agree[field] += 1
            else:
                mismatches.append((g["comment_id"], g["comment_text"], field, g[field], ours[field],
                                   row["reason"]))
        if g["side_effect_flag"] == "true" and ours["side_effect_flag"] == "false":
            missed_side_effects += 1

    n = len(gold)
    all_three = n - len({m[0] for m in mismatches})
    lines = ["# Bonus A: LLM labels vs. labelled_sample.csv", "",
             f"Sample size: {n} comments.", "",
             "| Field | Agreement |", "|---|---|"]
    lines += [f"| {f} | {agree[f]}/{n} ({100 * agree[f] / n:.0f}%) |" for f in FIELDS]
    lines += [f"| all three fields | {all_three}/{n} ({100 * all_three / n:.0f}%) |", "",
              f"**Missed side effects (team said true, we said false): {missed_side_effects}**", "",
              "## Disagreements", "",
              "| Comment | Text | Field | Team | Pipeline | Pipeline reason |", "|---|---|---|---|---|---|"]
    lines += [f"| {c} | {t} | {f} | {gv} | {ov} | {r} |".replace("\n", " ")
              for c, t, f, gv, ov, r in mismatches]
    out = Path("output") / "evaluation.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:9 + len(FIELDS)]))
    print(f"\nDetails in {out}")


if __name__ == "__main__":
    main()
