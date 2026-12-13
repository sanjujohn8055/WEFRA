"""Bonus B: run the pipeline automatically when a new delivery folder appears.

    python watch.py              # checks data/ every 60 seconds
    python watch.py --once       # check one time and exit (for Windows Task Scheduler / cron)

A folder counts as "new" if its name is not in the pipeline_runs table yet.
We wait until its files have not changed for 30 seconds, so we never start
on a folder that is still being copied.
"""
import argparse
import time
from pathlib import Path

from main import run
from pipeline.db import connect

DATA_DIR = Path("data")


def is_stable(folder, quiet_seconds=30):
    newest = max((f.stat().st_mtime for f in folder.glob("*.csv")), default=0)
    return newest and time.time() - newest > quiet_seconds


def new_deliveries():
    con = connect()
    done = {r[0] for r in con.execute("SELECT DISTINCT delivery FROM pipeline_runs")}
    con.close()
    return sorted(f for f in DATA_DIR.iterdir()
                  if f.is_dir() and (f / "comments.csv").exists() and f.name not in done)


def check_once():
    for folder in new_deliveries():
        if is_stable(folder):
            print(f"New delivery found: {folder}")
            run(folder)
        else:
            print(f"{folder} is still being copied, will try again later")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--every", type=int, default=60, help="seconds between checks")
    args = parser.parse_args()
    if args.once:
        check_once()
    else:
        print(f"Watching {DATA_DIR}/ for new delivery folders (Ctrl+C to stop)")
        while True:
            check_once()
            time.sleep(args.every)
