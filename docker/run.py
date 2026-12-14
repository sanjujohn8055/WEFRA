"""What the pipeline container does when you run `docker compose up`.

1. wait until PostgreSQL accepts connections
2. (unless SKIP_LLM=1) wait until Ollama has downloaded the model
3. (if IMPORT_LLM_CACHE=1) load the cached LLM answers from data/llm_cache_*.json
4. process every data/delivery_* folder in order with the normal pipeline (main.py)
5. serve output/ on port 8080, so the report opens at http://localhost:8080/report.html
"""
import functools
import http.server
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so 'pipeline' can be imported

SKIP_LLM = os.getenv("SKIP_LLM", "0") == "1"
MODEL = os.getenv("LLM_MODEL", "qwen2.5:3b")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434")


def wait_for(what, check, seconds=3600):
    print(f"waiting for {what} ...", flush=True)
    start = time.time()
    while time.time() - start < seconds:
        try:
            if check():
                print(f"{what} is ready", flush=True)
                return
        except Exception:
            pass
        time.sleep(5)
    sys.exit(f"{what} did not become ready")


def database_ready():
    from pipeline.db import connect
    connect().close()
    return True


def model_ready():
    with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=5) as resp:
        names = [m["name"] for m in json.load(resp)["models"]]
    return MODEL in names or f"{MODEL}:latest" in names


def run(*args):
    print("$", " ".join(args), flush=True)
    subprocess.run([sys.executable, "-u", *args], check=True)


if __name__ == "__main__":
    wait_for("PostgreSQL", database_ready)
    if not SKIP_LLM:
        wait_for(f"Ollama model {MODEL} (first start downloads ~2 GB)", model_ready)
    if os.getenv("IMPORT_LLM_CACHE", "1") == "1":
        for cache in sorted(Path("data").glob("llm_cache_*.json")):
            run("scripts/llm_cache.py", "import", str(cache))
    for folder in sorted(p for p in Path("data").iterdir() if (p / "comments.csv").exists()):
        run("main.py", str(folder), *(["--skip-llm"] if SKIP_LLM else []))

    print("\nDone. Open http://localhost:8080/report.html  (Ctrl+C to stop)", flush=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory="output")
    http.server.ThreadingHTTPServer(("0.0.0.0", 8080), handler).serve_forever()
