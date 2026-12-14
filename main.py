"""Run the whole pipeline for one delivery folder.

    python main.py data/delivery_1
    python main.py data/delivery_2

Steps:
  1. load + clean the CSV files into SQLite (output/wefra.db)
  2. enrich products with openFDA side effects (only once per ingredient)
  3. classify new or changed comments with the LLM
  4. export output/classified_comments.csv and build output/report.html

Running the same folder twice is safe: nothing is duplicated and the LLM is
not called again for comments it has already seen.

Options:
  --skip-llm   load, clean and enrich only (useful to test without a model)
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

from pipeline import classify, export, load, openfda, report
from pipeline.db import connect


def run(folder, skip_llm=False):
    folder = Path(folder)
    if not (folder / "comments.csv").exists() and not (folder / "posts.csv").exists():
        sys.exit(f"{folder} does not look like a delivery folder (no comments.csv / posts.csv)")
    delivery = folder.name
    started = datetime.now().isoformat(timespec="seconds")
    con = connect()

    print(f"[1/4] Loading and cleaning {folder}")
    n_prod = load.load_products(con, folder, delivery)
    n_camp = load.load_campaigns(con, folder, delivery)
    n_post = load.load_posts(con, folder, delivery)
    n_rows, new_ids, changed_ids = load.load_comments(con, folder, delivery)
    relinked = load.relink_orphans(con)
    con.commit()
    print(f"  products {n_prod}, campaigns {n_camp}, posts {n_post}, comment rows {n_rows}")
    print(f"  new comments {len(new_ids)}, changed comments {len(changed_ids)}, "
          f"orphans re-linked {relinked}")

    # Log the run now; llm_calls stays empty until the LLM step finishes, so an
    # interrupted run is visible in the history.
    run_id = con.execute(
        "INSERT INTO pipeline_runs (delivery, started_at, comments_in, new_comments, "
        "changed_comments) VALUES (?, ?, ?, ?, ?) RETURNING id",
        (delivery, started, n_rows, len(new_ids), len(changed_ids))).fetchone()[0]
    con.commit()

    print("[2/4] Enriching with openFDA")
    openfda.enrich(con)
    con.commit()

    todo = classify.ids_needing_classification(con)
    if skip_llm:
        print(f"[3/4] Labelling {len(todo)} comments from the LLM cache only (--skip-llm)")
    else:
        print(f"[3/4] Classifying {len(todo)} comments with the LLM")
    llm_calls = classify.classify_comments(con, todo, cache_only=skip_llm)
    print(f"  LLM calls: {llm_calls} (the rest came from the cache or were empty)")

    con.execute("UPDATE pipeline_runs SET llm_calls = ? WHERE id = ?", (llm_calls, run_id))
    con.commit()

    print("[4/4] Exporting results")
    n = export.export_csv(con)
    path = report.build_report(con)
    print(f"  {export.CSV_PATH} ({n} rows)\n  {path}")
    con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Process one delivery folder.")
    parser.add_argument("folder", help="e.g. data/delivery_1")
    parser.add_argument("--skip-llm", action="store_true", help="do not call the LLM")
    args = parser.parse_args()
    run(args.folder, skip_llm=args.skip_llm)
