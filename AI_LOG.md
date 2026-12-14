# AI_LOG

## Which AI tools I used

| Tool | What for |
|---|---|
| **Claude (Anthropic, Claude Code)** | Wrote most of the code in this repository (pipeline, SQL schema, HTML report, tests) and the first drafts of README and this log, from the case brief. It also profiled the data, ran the pipeline and tuned the prompt. I asked it to explain every part in simple English so I can explain and change it myself. |
| **qwen2.5:3b via Ollama (local)** | The LLM *inside* the pipeline that labels each comment (topic, sentiment, side-effect flag, reason). Chosen because it runs locally for free, no API key, and no comment data leaves the machine. |

How the work was checked: every cleaning rule was checked against the actual
data first (small pandas/SQL queries), the cleaning and side-effect rules have
unit tests (`tests/`), and the LLM output was read in the report and the
database, not just trusted. The mistakes below were found that way.

## Things the AI got wrong, how I noticed, and what I did

### 1. The first prompt made the LLM *invent* side effects
**What happened:** Prompt v1 contained a list of example symptoms ("dizziness,
grogginess, dry mouth, …"). The small model started copying from that list:
`"@ben_hh look at this 😴"` was flagged with the reason *"grogginess or tiredness
the next day"*, and `"Sodbrennen nach 5 Minuten weg"` with *"redness and swelling"*.
6 of the first 25 comments were flagged, most of them wrongly.
**How I noticed:** I opened the first version of the report after 25 comments
and read the "needs human review" list. The reasons did not match the texts.
**Fix:** Prompt v2 makes the model first copy the **exact symptom words from the
comment** (`symptom_words`) before deciding, adds short examples including
negative ones ("dann brennt es wieder" = heartburn back, not a side effect), and
explicitly lists what is *not* a side effect. I built a 30-comment test set
(`scripts/prompt_check.py`) to compare versions: v2 got 26/30 right with
**0 missed side effects**. I restarted the run with v2.

### 2. The model still confuses "the problem the product treats" with a side effect
**What happened:** Even with v2, qwen2.5:3b flags comments like
`"Sodbrennen nach 5 Minuten weg"` (symptom_words: "Sodbrennen"),
`"Hat bei meinem Reflux gar nicht geholfen"` or `"still awake at 3am"`. Heartburn,
reflux and insomnia are what the products *treat*, not side effects.
**How I noticed:** Reading the `symptom_words` the model returned for the
flagged comments in the database after ~400 comments.
**What I did:** Per the brief, a false alarm is acceptable and a miss is not,
so I did **not** let code un-flag these (a rule like "ignore 'juckt'" could hide
"juckt jetzt viel schlimmer", which *is* a reaction). Instead the review list
gets a **priority**: "high" when a symptom word is also found in the text,
"check" when only the LLM flagged it. Nothing is hidden, but the reviewer starts
with the clear cases. A bigger model is the real fix (see README "next steps").

### 3. My assumption that parallel requests would speed up the LLM was wrong
**What happened:** With ~2,100 unique texts at ~5–7 s each, the first run takes
hours. The AI suggested sending 4 requests at once (`OLLAMA_NUM_PARALLEL=4`
plus a thread pool).
**How I noticed:** I measured it instead of trusting it: 5.63 s per comment with
1 worker vs. 5.74 s with 4. On a CPU the model is already using all cores, so
parallel requests only wait for each other. The Ollama log confirmed that
generating the answer (~9 tokens/s) is the bottleneck, not the prompt.
**What I did:** Kept the option (`LLM_WORKERS`, useful with a GPU or a hosted
API) but default to 1. The real time savings came from asking the LLM **once per
unique text** (cache) — 3,030 comments became ~2,100 calls — and from Ollama
reusing the cached system prompt between requests.

### 4. The LLM missed a real side effect – the safety net caught it
**What happened:** `"Ich hatte danach Herzrasen #empfehlung"` ("I had a racing
heart afterwards") was labelled by the LLM as *not* a side effect, with the
reason "The person recommends the product after experiencing heart
palpitations" – it noticed the symptom but let the hashtag win.
**How I noticed:** listing all comments where the keyword safety net overrode
the LLM (`source = 'llm+safety_net'`, 21 comments) and reading them.
**Why it matters:** this is exactly why the LLM is not trusted alone for the
side-effect rule. Without layer 2 this would have been a missed side effect.

### Smaller things I caught
* **Keyword false match:** the safety-net word `rot und` (rot = red) would also
  match "B**rot und** Butter". Fixed with a word boundary (`\brot`), found while
  reviewing the regex.
* **Missing keywords:** the first keyword list did not contain "Wüste" (desert,
  for dry mouth), "Bauchkrämpfe" (cramps) or "red spots". I found them by
  comparing the LLM's `symptom_words` with what the safety net matched, and
  added them.
* **openFDA noise:** the first API answer's top "side effects" were
  `OFF LABEL USE` and `DRUG INEFFECTIVE`. These are not reactions, so they are
  filtered out.
* **Unix timestamps:** the AI first assumed all dates were local time; for
  `1772068860` that is ambiguous. I documented the decision (UTC) in the README.
