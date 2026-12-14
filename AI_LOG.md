# AI_LOG

## Which AI tools I used

I used two AI tools for this case:

- **Claude Code (Anthropic).** To be upfront: Claude wrote most of the code in
  this repo. That includes the pipeline, the database schema, the HTML report and
  the tests, plus first drafts of the README and this log. It also looked through
  the data for problems, ran the pipeline and tuned the prompt. I told it what I
  wanted, based on the brief, and asked it to explain every part in plain English
  so I understand the code and can change it myself.
- **qwen2.5:3b, running locally with Ollama.** This is the LLM inside the
  pipeline. It labels each comment with a topic, a sentiment, a side-effect flag
  and a reason. I picked it because it's free, needs no API key, and the comments
  never leave the machine.

I didn't want to just trust the output. So every cleaning rule was checked
against the real data first, the important rules have unit tests, and we read
through the LLM's labels in the report and the database. That's how the
mistakes below were found.

## What the AI got wrong (and how we noticed)

### 1. The first prompt made the model invent side effects

The first version of the prompt listed example symptoms like dizziness,
grogginess and dry mouth. The small model started copying from that list. One
comment was just "@ben_hh look at this 😴", and it was flagged for "grogginess
the next day". "Sodbrennen nach 5 Minuten weg" was flagged for "redness and
swelling". After the first 25 comments, 6 were flagged and most were wrong.

**How we noticed:** we opened the report early and read the review list. The
reasons simply didn't match the comments.

**Fix:** the prompt now asks the model to copy the *exact words* from the
comment that describe a symptom before it decides anything. It also includes a
few short examples, some of which are *not* side effects (like "dann brennt es
wieder", where the heartburn just comes back). We tested the old and new
versions on 30 tricky comments (`scripts/prompt_check.py`). The new one got 26
of 30 right and missed no side effects, so the full run used that version.

### 2. It mixes up "what the product treats" with a side effect

Even the better prompt still flags things like "Sodbrennen weg", "hat bei
meinem Reflux nicht geholfen" or "still awake at 3am". Heartburn, reflux and
bad sleep are what the products are *for*. They aren't side effects.

**How we noticed:** by reading the symptom words the model returned for the
flagged comments in the database.

**What I did about it:** the brief says a false alarm is fine but a missed side
effect is not. So I didn't want code that quietly un-flags these. A rule like
"ignore itching" would also hide "the itching got much worse", and that *is* a
reaction. Instead, the review list now has a priority. "High" means a symptom
word is also in the text. "Check" means only the LLM flagged it. Nothing gets
hidden, but the reviewer can start with the clear cases. The real fix would be a
bigger model.

### 3. Running requests in parallel didn't make it faster

Labelling about 2,100 unique texts at 5 to 7 seconds each takes hours. Claude
suggested sending 4 requests to Ollama at the same time.

**How we noticed:** we timed it instead of assuming. It was 5.6 seconds per
comment with 1 request and 5.7 seconds with 4. On a CPU the model already uses
every core, so the extra requests just wait their turn. The setting is still
there (`LLM_WORKERS`) for a GPU or a hosted API, but it defaults to 1. What
actually saved time was asking the LLM only once per unique text. Lots of
comments are exact copies, so 3,030 comments needed about 2,100 calls.

### 4. The model missed a real side effect, but the safety net caught it

"Ich hatte danach Herzrasen #empfehlung" means "I had a racing heart afterwards".
The LLM said it was *not* a side effect, and its reason was "the person
recommends the product after experiencing heart palpitations". It saw the
symptom and still let the hashtag win.

**How we noticed:** we went through all 21 comments where the keyword safety net
overruled the LLM.

**Why it matters:** this is exactly why I don't rely on the LLM alone for side
effects. Without the keyword check, this one would have been missed.

### Smaller things

- The keyword "rot und" (German for "red and") would also have matched "Brot und
  Butter". We added a word boundary to fix it.
- The first keyword list was missing "Wüste" (as in "my mouth is like a
  desert"), "Bauchkrämpfe" and "red spots". We found them by comparing what the
  LLM flagged with what the keywords caught.
- openFDA's top "side effects" included `OFF LABEL USE` and `DRUG INEFFECTIVE`.
  Those describe how the drug was used, not a reaction, so they're filtered out.
- Unix timestamps in the data could be read as UTC or as local time. I went with
  UTC and noted it in the README.
- Docker (bonus C) was also written by Claude. The first PostgreSQL test crashed:
  some report queries used SQLite-only tricks (`SUM(x = 'y')`, `GROUP_CONCAT`,
  `INSERT OR REPLACE`), and `--skip-llm` left the database with no labels at all,
  so the report had nothing to draw. We switched to SQL that both databases
  understand and made `--skip-llm` use the saved answers. After that, the
  PostgreSQL run gave exactly the same CSV as the SQLite run.
