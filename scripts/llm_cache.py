"""Export / import the LLM answers (the llm_cache table) as a JSON file.

    python scripts/llm_cache.py export data/llm_cache_qwen2.5-3b.json
    python scripts/llm_cache.py import data/llm_cache_qwen2.5-3b.json

Why: labelling ~2,400 unique texts with qwen2.5:3b takes about 3 hours on a
laptop CPU. The answers are cached by text fingerprint + model name, so a new
database (for example PostgreSQL in Docker) can start from the answers we
already have. Only texts that are not in the file are sent to the LLM. Every
label still comes from the same model and the same rules (safety net etc.).
Works with SQLite and PostgreSQL (see pipeline/db.py).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline.db import connect  # noqa: E402


def export_cache(path):
    con = connect()
    rows = [{"text_hash": r["text_hash"], "model": r["model"], "response": json.loads(r["response"])}
            for r in con.execute("SELECT text_hash, model, response FROM llm_cache ORDER BY text_hash")]
    Path(path).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    print(f"exported {len(rows)} cached LLM answers to {path}")


def import_cache(path):
    con = connect()
    n = 0
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            con.execute("INSERT INTO llm_cache VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                        (r["text_hash"], r["model"], json.dumps(r["response"], ensure_ascii=False)))
            n += 1
    con.commit()
    print(f"imported {n} cached LLM answers from {path} (existing ones kept)")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("export", "import"):
        sys.exit(__doc__)
    (export_cache if sys.argv[1] == "export" else import_cache)(sys.argv[2])
