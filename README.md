# Campaign Comment Insights – WEFRA LIFE case study

A small, re-runnable Python pipeline that turns messy social media exports for
Halvoria Pharma (fictional) into a clean SQLite database, enriches it with
openFDA side-effect data, labels every comment with a local LLM, and shows the
results on a web page.

```
CSV delivery folder ──► load + clean ──► SQLite ──► openFDA ──► LLM labels ──► CSV export + report.html
```

* `output/report.html` – the web report (open it in any browser, no server needed)
* `output/classified_comments.csv` – final labels with exactly the columns
  `comment_id, topic, sentiment, side_effect_flag, reason`
* `output/evaluation.md` – bonus A, our labels vs. the team's 20 labelled comments
* `AI_LOG.md` – which AI tools were used and what they got wrong

---

## 1. Setup and run (Windows)

You need Python 3.10+ and [Ollama](https://ollama.com/download). **No pip
packages are needed** – the pipeline only uses Python's standard library
(`sqlite3`, `csv`, `urllib`, `json`).

```powershell
# 1. get the local model (once, ~2 GB)
ollama pull qwen2.5:3b

# 2. (optional) a virtual environment, so nothing touches your system Python
python -m venv C:\Users\<you>\venvs\wefra-case
C:\Users\<you>\venvs\wefra-case\Scripts\activate

# 3. (optional, saves hours) load my saved LLM answers, so only unseen texts go to the model
python scripts/llm_cache.py import data/llm_cache_qwen2.5-3b.json

# 4. run the pipeline, from the project folder
python main.py data/delivery_1
python main.py data/delivery_2

# 5. open the report
start output\report.html
```

macOS / Linux: the same commands, `source venv/bin/activate`, `open output/report.html`.

Other useful commands:

| Command | What it does |
|---|---|
| `python main.py data/delivery_1 --skip-llm` | no LLM calls: labels come from saved answers only, the rest get the safe fallback (flagged) and go to the LLM next run |
| `python evaluate.py` | bonus A: compare with `labelled_sample.csv` |
| `python watch.py` | bonus B: process new `data/delivery_*` folders automatically |
| `python watch.py --once` | the same, one check – for Windows Task Scheduler |
| `python -m unittest discover tests` | unit tests for cleaning and the side-effect rule |
| `python scripts/prompt_check.py` | try the prompt on 30 tricky comments |

### Choosing the LLM

The LLM is chosen with environment variables, the code does not change:

```powershell
# default: local Ollama
$env:LLM_PROVIDER="ollama"; $env:LLM_MODEL="qwen2.5:3b"

# any OpenAI-compatible server, e.g. llama.cpp / LM Studio on localhost:8080
$env:LLM_PROVIDER="openai"; $env:OPENAI_BASE_URL="http://localhost:8080/v1"; $env:LLM_MODEL="local"

# or OpenAI / Gemini (OpenAI-compatible endpoint) with a key
$env:LLM_PROVIDER="openai"; $env:OPENAI_API_KEY="..."; $env:LLM_MODEL="gpt-4o-mini"
```

The LLM cache is stored per model, so switching models re-labels everything
with the new model, while re-running with the same model costs nothing.

### Run everything with Docker (bonus C)

Docker starts three small "boxes" (containers) for you, so you don't need to
install Python, a database or Ollama yourself:

| Container | What it does |
|---|---|
| `db` | **PostgreSQL** database (instead of the SQLite file) |
| `ollama` | the local LLM; downloads `qwen2.5:3b` the first time (~2 GB) |
| `pipeline` | runs `main.py` on every folder in `data/` (delivery_1, then delivery_2, ...) and then shows the report |

```bash
docker compose up --build
# then open http://localhost:8080/report.html
```

**Quick run** (no model download, about a minute): the LLM answers from my own
run are saved in `data/llm_cache_qwen2.5-3b.json`. They are always loaded into
the database first, so even the full run only asks the LLM about texts it has
never seen. To skip the LLM container completely:

```bash
SKIP_LLM=1 docker compose up --build db pipeline          # Mac / Linux
$env:SKIP_LLM=1; docker compose up --build db pipeline    # Windows PowerShell
```

With `SKIP_LLM=1` a comment that is not in the saved answers gets the safe
fallback (flagged for review) and is sent to the LLM on the next normal run.

How it works:

* The same code runs on both databases. `pipeline/db.py` picks PostgreSQL when the
  `DATABASE_URL` setting starts with `postgres`, otherwise SQLite. The SQL uses only
  things both understand (`ON CONFLICT`, `CASE WHEN`, `RETURNING`); the small
  `PostgresConnection` class turns SQLite's `?` placeholders into PostgreSQL's `%s`.
* The database lives in a Docker volume, so `docker compose up` a second time
  re-runs the deliveries and finds **0 new comments and 0 duplicates**, exactly like
  the SQLite version. `docker compose down -v` deletes the volume for a clean start.
* `data/` and `output/` are shared with your computer: drop a new delivery folder
  into `data/` and restart (`docker compose restart pipeline`); the CSV and report
  appear in your normal `output/` folder.
* Tested: the PostgreSQL run gives the identical `classified_comments.csv` as the
  SQLite run (3,464 comments, 491 flagged), and a new test comment went through
  the Ollama container live.

---

### What the report shows

`output/report.html` is one self-contained HTML file (plain HTML/CSS bars, no chart library):

1. Pipeline diagram with live numbers, and summary tiles
2. Topics per product (stacked bars) and comments per month (side effects highlighted)
3. Sentiment per campaign
4. Side effects per product: what people mention vs. openFDA's top 10 for the ingredient
5. "Needs human review" list with priority and a filter box
6. Data-quality fixes (one bar per problem)
7. Delivery 1 vs. delivery 2: duplicates removed, new, edited, unchanged; 0 duplicates in the database
8. Checking the AI: confusion matrices against the team's 20 labelled comments

Every chart shows its numbers on hover and has a "Show as table" option.

---

## 2. Project structure

```
main.py                    one command per delivery folder: python main.py data/delivery_2
pipeline/
  db.py                    schema (tables, keys, relationships); SQLite or PostgreSQL
  clean.py                 small cleaning functions (dates, numbers, ids, text)
  load.py                  reads a delivery folder, cleans and upserts each table
  openfda.py               top side effects per active ingredient (openFDA count API)
  llm.py                   talks to the LLM (Ollama or OpenAI-compatible)
  classify.py              side-effect rule: prompt + safety net + fail-safe, caching
  export.py                writes output/classified_comments.csv
  report.py                builds output/report.html
prompts/classify_comment.txt   the LLM prompt (kept in its own file, as asked)
evaluate.py                bonus A
watch.py                   bonus B
tests/test_clean.py        unit tests
scripts/prompt_check.py    quick prompt test set
scripts/llm_cache.py       export / import the saved LLM answers (JSON lines)
Dockerfile, docker-compose.yml, docker/run.py, requirements-docker.txt   bonus C
data/llm_cache_qwen2.5-3b.json   saved LLM answers, so Docker needs no model to reproduce my results
data/delivery_1, delivery_2    the exports
```

---

## 3. Database design

```mermaid
erDiagram
    products ||--o{ campaigns : "has"
    campaigns ||--o{ posts : "has"
    posts |o--o{ comments : "has (NULL = orphan)"
    comments ||--o| classifications : "labelled as"
    products }o--o{ openfda_reactions : "ingredient_name"
    classifications }o--|| llm_cache : "text_hash"

    products {
        TEXT product_id PK
        TEXT product_name
        TEXT category
        TEXT form
        TEXT active_ingredient
        TEXT ingredient_name
        TEXT launch_date
    }
    campaigns {
        TEXT campaign_id PK
        TEXT product_id FK
        TEXT campaign_name
        TEXT start_date
        TEXT end_date
        REAL budget_eur
        TEXT target_age
    }
    posts {
        TEXT post_id PK
        TEXT campaign_id FK
        TEXT platform
        TEXT published_at
        INTEGER impressions
        INTEGER likes
    }
    comments {
        TEXT comment_id PK
        TEXT post_id FK "NULL if post missing"
        TEXT orphan_post_id "original post id"
        TEXT author_handle
        TEXT created_at
        TEXT edited_at
        TEXT comment_text
        TEXT text_hash
        INTEGER likes
        TEXT first_delivery
        TEXT last_delivery
    }
    classifications {
        TEXT comment_id PK
        TEXT text_hash
        TEXT topic
        TEXT sentiment
        INTEGER side_effect_flag
        TEXT reason
        TEXT source "llm / llm+safety_net / empty / fallback"
        TEXT model
    }
    llm_cache {
        TEXT text_hash PK
        TEXT model
        TEXT response
    }
    openfda_reactions {
        TEXT ingredient_name PK
        TEXT reaction PK
        INTEGER rank
        INTEGER report_count
    }
```

Helper tables: `data_issues` (every data problem found and the action taken)
and `pipeline_runs` (one row per run: new / changed comments, LLM calls).

Why this design:

* **The chain comment → post → campaign → product** is modelled with foreign
  keys, exactly as in the exports. Product data is stored once, not repeated
  in every comment.
* **Labels are a separate table** (`classifications`), not columns on
  `comments`. Raw data and AI output stay apart, and each label remembers
  *which version of the text* it belongs to (`text_hash`). This is how the
  pipeline knows a comment was edited and must be labelled again.
* **`llm_cache`** stores one LLM answer per unique text. About 30% of the
  comments are exact copies (spam, copy-paste), so delivery 1 needs ~2,100 LLM
  calls instead of ~3,000.

---

## 4. How re-running works (task 6)

* Every insert is an **upsert** (`INSERT ... ON CONFLICT DO UPDATE`), keyed by
  the primary key from the export. Running the same folder twice changes nothing.
* For comments we compare the fingerprint (`text_hash`) of the **cleaned** text:
  * new id → insert, label it
  * same id, same text → only refresh likes / `last_delivery`, no LLM call
  * same id, different text → update text and `edited_at`, label it again
  * same id, but the database already has a *newer* edit → keep the newer one
* Only comments without a label, or whose label belongs to an old text, are
  sent to the LLM (`ids_needing_classification`). This also makes an
  interrupted run continue where it stopped.
* If a missing post arrives in a later delivery, its orphan comments are
  linked to it automatically (`relink_orphans`).

Result on the real data (the "Pipeline runs" table at the bottom of the report):

| Run | Comment rows | New | Changed | LLM calls |
|---|---|---|---|---|
| delivery_1 | 3,105 (3,030 unique ids) | 3,030 | 0 | 2,139 unique texts |
| delivery_2 | 514 (503 unique ids) | 434 | 30 | 257 |
| delivery_2 again | 514 | 0 | 0 | **0** |
| delivery_1 again | 3,105 | 0 | 0 | **0** |

Delivery 2's 69 known comments: 30 were really edited (15 of them added a side
effect, e.g. *"— NACHTRAG: Stundenlang komischer Metallgeschmack"*; all 15 are
flagged), the other 39 were identical, so the LLM was not called for them.

Note: the first delivery_1 run was interrupted twice (the cloud machine
restarted / a time limit) and simply resumed with the same command, because
finished LLM answers are saved every 25 texts. That is why the run history in
the report shows delivery_1 with 0 new comments and 689 LLM calls: the earlier,
interrupted runs had already inserted the comments and made the other calls.

---

## 5. Data cleaning: what I found, what I did, and why

Every fix is also logged per record in the `data_issues` table and summarised
in section 4 of the report.

| Where | Problem found | What I did | Why |
|---|---|---|---|
| campaigns | `C05` appears twice (identical) | kept one | duplicates would double-count |
| campaigns | `C07` has product `P1` instead of `P01` | normalised to `P01` | same id, other format; otherwise the FK to products fails and the campaign is lost |
| campaigns | `C02` start date `01.12.2025` (German format) | converted to ISO `2025-12-01` | one date format makes sorting and comparing work |
| campaigns | `C04` budget `25.000` | read as 25,000 € | German thousands dot, not 25 € (all other budgets are thousands) |
| posts | `PO0011` appears twice (identical) | kept one | duplicate |
| posts | platform as `FB`, `facebook`, `IG`, `Insta`, `tiktok`, `youtube`, `YT` | mapped to Facebook / Instagram / TikTok / YouTube | so per-platform numbers are not split |
| posts | impressions like `86.073`, `209.190` | read as 86,073 / 209,190 | thousands dot; impressions are whole numbers |
| posts | impressions empty (`PO0023`, `PO0058`, …) | stored as `NULL` | unknown is not zero; 0 would make averages wrong |
| comments | 75 ids twice in delivery 1 (identical rows) | kept one | duplicates |
| comments | same id twice in delivery 2 with **different** text (`CM000276`) | kept the version with the latest `edited_at` | the edited version is the current one, and here it adds a second side effect |
| comments | `created_at` in **6 formats**: `2026-05-25 20:33:00`, ISO `…T…Z`, `11.08.2026 17:52`, `12/31/2025 02:16 PM`, Unix time `1772068860` | all converted to `YYYY-MM-DD HH:MM:SS` | `MM/DD/YYYY` was checked against the data: the first number is never > 12, the second often is, so it is US month/day. Unknown future formats raise an error instead of being silently dropped |
| comments | text `NULL`, `n/a`, blank (42 rows) | kept the row, empty text, labelled `other / neutral / false` without the LLM | nothing to analyse; keeping them keeps the comment counts honest |
| comments | HTML entities `&lt;3` | decoded to `<3` | so the LLM and the report see the real text |
| comments | leading/trailing spaces and line breaks (e.g. `CM001460`) | trimmed | cleaner text; and edits are detected on the cleaned text, so a later export that only changes spacing does not trigger a new LLM call |
| comments | 25 comments (delivery 1) point to posts that do not exist (`PO9xxx`) | see the question below | |
| openFDA | top results include `OFF LABEL USE`, `DRUG INEFFECTIVE` | filtered out | these describe how a drug was used, not a side effect |

Assumptions I made:

* Unix timestamps are UTC; the other formats have no time zone, so I treat them
  as the same (local) time. The difference is at most 2 hours, which does not
  matter for this analysis.
* An edited comment in a later delivery is the truth, an older version never
  overwrites a newer one.

### Question: *Some comments point to posts that do not exist. What did you do with them, and why?*

**I kept them.** A comment like *"I was nauseous all night after the second
tablet"* is exactly what the client must not miss, and it does not become less
important because its post is missing from the export. Deleting it would break
the side-effect rule.

How: the comment is stored with `post_id = NULL` (so the foreign key stays
valid) and the original id in `orphan_post_id` (so no information is lost).
These comments are labelled like all others, listed **first** in the "needs
human review" list as "unknown post PO9682", and counted separately in the
report. They are left out of "sentiment per campaign", because we cannot know
the campaign. If the missing post arrives in a later delivery, the comment is
linked to it automatically. I would also report the missing post ids back to
whoever makes the export – it is probably a bug on their side.

---

## 6. openFDA enrichment

One request per ingredient, letting openFDA do the counting:

```
https://api.fda.gov/drug/event.json
  ?search=patient.drug.openfda.generic_name:"diphenhydramine"
  &count=patient.reaction.reactionmeddrapt.exact
  &limit=50
```

The ingredient name is cleaned first (`Diphenhydramine HCl 50 mg` →
`diphenhydramine`, dose and salt removed). The top 10 real reactions are
stored in `openfda_reactions`. An ingredient is only fetched once; if the API
is down the pipeline prints a warning and continues.

Limitation (worth knowing): openFDA counts *every* report in which the drug
appears, including as one of many drugs a very sick patient took. That is why
diphenhydramine shows "infusion related reaction" (it is given before
infusions in hospitals) and calcium carbonate shows "chronic kidney disease".
These numbers are not comparable 1:1 with an OTC product's social media
comments – the report shows them side by side as context, not as a match.

---

## 7. The LLM step and the side-effect rule

> "Never miss a possible side effect. A false alarm is fine; a missed one is not."

The prompt is in `prompts/classify_comment.txt`. The model is a small local
one (`qwen2.5:3b` via Ollama, temperature 0), so I built four layers of
protection instead of trusting it blindly:

1. **Prompt**: the model must first copy the *exact symptom words* from the
   comment (`symptom_words`), then decide the flag. Asking for evidence first
   stopped it from inventing symptoms (version 1 of the prompt flagged
   "@ben_hh look at this 😴" as "grogginess"). It also says: if unsure, true.
2. **Keyword safety net** (`classify.py`): German + English symptom words
   (Schwindel, Verstopfung, rash, swollen, dry mouth, …). If one is found and
   the LLM said "no", the comment is flagged anyway and the reason says
   "Safety net: …". `brennt es wieder` / `the burning is back` is excluded,
   because that is the heartburn coming back, not a side effect.
3. **Consistency**: `side_effect_flag = true` ⇔ `topic = side_effect`, enforced
   in code (the brief's rule), even for spam that contains a side effect.
4. **Fail-safe**: if the LLM gives an invalid answer twice (or is down), the
   comment is flagged for human review instead of silently skipped, and it is
   retried on the next run.

Ollama's *structured outputs* (a JSON schema with the allowed topic and
sentiment values) make sure the answer is always valid JSON with allowed values.

### Results

* 3,464 comments labelled: 491 flagged for human review (Calmeryn 89, Gastrelle
  194, Dermolyx 201, unknown post 7), 347 spam.
* The safety net caught **21** comments the LLM said were fine. One was a real
  miss: *"Ich hatte danach Herzrasen"* (racing heart) – the LLM read it as a
  recommendation. The others are negations like *"null Nebenwirkungen"*:
  false alarms, which the rule allows.
* Against the team's 20 labelled comments (`output/evaluation.md`):
  side_effect_flag 19/20, sentiment 19/20, topic 16/20, **0 missed side effects**.
  The one flag error is a false alarm ("hat an meinen Ellbogen nichts verändert").
* Weak spot: the small model often flags the product's own purpose
  ("Sodbrennen weg", "still awake at 3am"). In the review list these show as
  priority **check** (352) vs. **high** (139, a symptom word was found too).

---

## 8. What I would do next with more time

* **Better model or a second opinion for the flag**: run a bigger model (or a
  hosted one) only on comments where the small model and the safety net disagree.
* **Measure recall properly**: label ~200 random comments by hand. 20 labelled
  comments are too few to prove "never miss".
* **Reviewer workflow**: let the human expert mark a flagged comment as
  "confirmed / false alarm" in the web page and store that in the database.
  Those decisions are perfect test data for improving the prompt.
* **Product detection for orphans**: many orphan comments name the product
  ("von Gastrelle…"), so we could at least assign the product.
* **Sharper openFDA query**: only count reports where the drug is the *suspect*
  drug and the route matches (topical for the cream).
* **A proper scheduler** for `watch.py` (cron or a small Docker service), and a
  GPU-enabled Ollama container for faster first runs.
* **Speed**: on a laptop CPU the 3B model needs ~3–5 s per comment. A GPU or a
  hosted API would make the first full run minutes instead of hours.
