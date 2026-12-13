"""Quick prompt test: run the LLM on a small set of tricky comments and print the result.

    python scripts/prompt_check.py

Used while tuning prompts/classify_comment.txt. It does not touch the database.
The expected flag comes from labelled_sample.csv plus comments that earlier
prompt versions got wrong.
"""
import csv
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline.classify import PROMPT_FILE, apply_rules, classify_text  # noqa: E402
from pipeline.llm import get_provider  # noqa: E402

EXTRA = [  # (text, expected side_effect_flag)
    ("Also seit Monaten die erste ruhige Nacht", False),
    ("Hmm meine Ekzemstellen sind mit Dermolyx fast weg...", False),
    ("Hmm finally I can sleep without scratching 🙏", False),
    ("Krass. Sodbrennen nach 5 Minuten weg mit Gastrelle 🙏", False),
    ("@ben_hh look at this 😴", False),
    ("Hilft 20 Minuten, dann brennt es wieder", False),
    ("Juckreiz weg ❤️ die Haut wo ich sie 6 Wochen benutzt habe sieht jetzt dünner aus, ist das normal? 😴", True),
    ("Ok so love it! Only weird thing: my mouth is like a desert every morning now", True),
    ("Earn 500€ a day from home 👉 bit.ly/fast-cash-84 — EDIT: My skin got red and swollen after using it", True),
    ("Am nächsten Morgen total benommen, wie ein Kater", True),
]

provider, prompt = get_provider(), PROMPT_FILE.read_text(encoding="utf-8")
with open("labelled_sample.csv", encoding="utf-8") as f:
    cases = [(r["comment_text"], r["side_effect_flag"] == "true") for r in csv.DictReader(f)] + EXTRA
wrong = 0
for text, expected in cases:
    start = time.time()
    answer = classify_text(provider, prompt, text)
    llm_flag = bool(answer and answer["side_effect_flag"])
    final = apply_rules(text, answer)["side_effect_flag"]
    ok = "ok " if final == expected else "BAD"
    wrong += final != expected
    print(f"{ok} {time.time() - start:4.1f}s llm={llm_flag!s:5} final={final!s:5} "
          f"{answer and answer['topic']:18} {text[:60]!r} | {answer and answer.get('symptom_words')!r}")
print(f"\n{len(cases) - wrong}/{len(cases)} side-effect flags as expected")
