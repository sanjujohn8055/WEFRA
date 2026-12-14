"""Classify comments with the LLM, following the side-effect rule:

    "Never miss a possible side effect. A false alarm is fine; a missed one is not."

We have four layers of protection:
  1. The prompt tells the LLM to answer true when unsure.
  2. A keyword "safety net" (German + English symptom words). If it finds a
     symptom word, the comment is flagged even if the LLM said no.
  3. Consistency: side_effect_flag true  <=> topic 'side_effect'.
  4. Fail-safe: if the LLM answer is broken twice, the comment is flagged
     for human review instead of being dropped.

Only comments that are new, or whose text changed, are classified. Identical
texts are answered from a cache, so the LLM sees each unique text once.
"""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from .clean import text_hash
from .llm import get_provider

PROMPT_FILE = Path("prompts") / "classify_comment.txt"
TOPICS = {"effect", "side_effect", "price_availability", "usage_question", "other", "spam"}
SENTIMENTS = {"positive", "neutral", "negative"}

# Symptom words that always mean "a human should look at this".
# (?!...) = "not followed by": 'brennt es wieder' / 'burning is back' is the
# heartburn coming back, not a side effect of the product.
SAFETY_NET = re.compile(r"""
    nebenwirkung | side.?effect | allerg |
    trocken\w*\s+mund | dry\s+mouth | mouth\s+is\s+like\s+a\s+desert |
    schwindel | dizz | übel | nause | felt\s+(a\s+bit\s+)?sick | erbrech | vomit |
    kopfschmerz | headache | ausschlag | rash | geschwollen | swollen | swelling |
    bläschen | blister | herzrasen | heart\s+(was\s+)?racing | palpitation |
    verstopf | constipat | blähung | bloat | durchfall | diarrh |
    metall | metallic | dünner | thinner | benommen | groggy | hangover |
    \bkater\b | \brot\s+und | \bred\s+and | wüste | desert | krämpf | cramp |
    pünktchen | red\s+spots | rote\s+flecken | herzklopfen | kribbel | tingl | fatigue |
    schlimmer | (got|getting|became)\s+worse |
    brannte | gebrannt | brennt(?!\s+es\s+wieder) | \bburn(ed|t|s)?\b(?!.*\b(back|again)\b)
""", re.IGNORECASE | re.VERBOSE)


def safety_net_hit(text):
    """Return the symptom word found in the text, or None."""
    m = SAFETY_NET.search(text)
    return m.group(0) if m else None


def _valid(answer):
    return (isinstance(answer, dict)
            and answer.get("topic") in TOPICS
            and answer.get("sentiment") in SENTIMENTS
            and isinstance(answer.get("side_effect_flag"), bool))


def classify_text(provider, prompt, text):
    """Ask the LLM (max. 2 tries). Returns (answer_dict or None)."""
    for _ in range(2):
        try:
            answer = provider.ask(prompt, text)
            if _valid(answer):
                return answer
        except Exception as e:  # timeout, bad JSON, server down ...
            print(f"  ! LLM error: {e}")
    return None


def apply_rules(text, answer):
    """Turn an LLM answer into the final label, applying layers 2-4."""
    if answer is None:  # layer 4: fail-safe
        return dict(topic="side_effect", sentiment="neutral", side_effect_flag=True,
                    reason="LLM gave no valid answer - flagged for human review to be safe",
                    source="fallback")
    result = dict(topic=answer["topic"], sentiment=answer["sentiment"],
                  side_effect_flag=answer["side_effect_flag"],
                  reason=str(answer.get("reason", "")).strip(), source="llm")
    if result["topic"] == "side_effect":           # layer 3
        result["side_effect_flag"] = True
    word = safety_net_hit(text)
    if word and not result["side_effect_flag"]:    # layer 2
        result["side_effect_flag"] = True
        result["reason"] = f"Safety net: symptom word '{word}' found. (LLM said: {result['reason']})"
        result["source"] = "llm+safety_net"
    if result["side_effect_flag"]:                 # layer 3
        result["topic"] = "side_effect"
    return result


def _ask_llm_for_unique_texts(con, provider, prompt, comment_ids):
    """Step A: call the LLM once for every unique text that is not cached yet.

    Several requests run at the same time (LLM_WORKERS, default 1). That only
    helps if the LLM server can work in parallel (Ollama: OLLAMA_NUM_PARALLEL).
    Database writes stay in this main thread, because SQLite connections
    should not be shared between threads.
    """
    placeholders = ",".join("?" * len(comment_ids))
    todo = [r[0] for r in con.execute(
        f"""SELECT DISTINCT comment_text FROM comments
            WHERE comment_id IN ({placeholders}) AND comment_text != ''
              AND text_hash NOT IN (SELECT text_hash FROM llm_cache WHERE model = ?)""",
        (*comment_ids, provider.model))]
    print(f"  {len(todo)} unique texts need the LLM", flush=True)
    workers = int(os.getenv("LLM_WORKERS", "1"))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        answers = pool.map(lambda text: (text, classify_text(provider, prompt, text)), todo)
        for i, (text, answer) in enumerate(answers, start=1):
            if answer is not None:  # failed answers are not cached, so they are retried next run
                con.execute("INSERT INTO llm_cache VALUES (?, ?, ?) ON CONFLICT (text_hash) "
                            "DO UPDATE SET model = excluded.model, response = excluded.response",
                            (text_hash(text), provider.model, json.dumps(answer, ensure_ascii=False)))
            if i % 25 == 0 or i == len(todo):
                con.commit()  # save progress, so an interrupted run can continue
                print(f"  LLM answered {i}/{len(todo)}", flush=True)
    return len(todo)


def classify_comments(con, comment_ids, cache_only=False):
    """Classify the given comments and store the results. Returns the number of LLM calls.

    cache_only=True (used by --skip-llm) makes no LLM calls: comments whose text is in
    the cache get that answer, the rest get the safe fallback and are retried next run."""
    if not comment_ids:
        return 0
    provider = get_provider()
    prompt = PROMPT_FILE.read_text(encoding="utf-8")
    llm_calls = 0 if cache_only else _ask_llm_for_unique_texts(con, provider, prompt, comment_ids)

    # Step B: label every comment, using the cached LLM answer for its text.
    for cid in comment_ids:
        row = con.execute("SELECT comment_text, text_hash FROM comments WHERE comment_id = ?",
                          (cid,)).fetchone()
        text, h = row["comment_text"], row["text_hash"]
        if not text:  # empty comment: nothing to analyse
            result = dict(topic="other", sentiment="neutral", side_effect_flag=False,
                          reason="Empty comment", source="empty")
        else:
            cached = con.execute("SELECT response FROM llm_cache WHERE text_hash = ? AND model = ?",
                                 (h, provider.model)).fetchone()
            result = apply_rules(text, json.loads(cached["response"]) if cached else None)
        con.execute(
            """INSERT INTO classifications VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (comment_id) DO UPDATE SET text_hash = excluded.text_hash,
                 topic = excluded.topic, sentiment = excluded.sentiment,
                 side_effect_flag = excluded.side_effect_flag, reason = excluded.reason,
                 source = excluded.source, model = excluded.model,
                 classified_at = excluded.classified_at""",
            (cid, h, result["topic"], result["sentiment"], int(result["side_effect_flag"]),
             result["reason"], result["source"], provider.model,
             datetime.now().isoformat(timespec="seconds")),
        )
    con.commit()
    return llm_calls


def ids_needing_classification(con):
    """Comments with no label yet, or whose text changed since they were labelled.

    This also picks up comments left over from an interrupted run.
    """
    return [r[0] for r in con.execute(
        """SELECT c.comment_id FROM comments c
           LEFT JOIN classifications k ON k.comment_id = c.comment_id
           WHERE k.comment_id IS NULL OR k.text_hash != c.text_hash
              OR k.source = 'fallback'   -- retry comments the LLM failed on
           ORDER BY c.comment_id""")]
