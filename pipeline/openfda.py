"""Enrichment: most reported side effects per active ingredient, from openFDA.

Instead of downloading thousands of reports, we let openFDA count for us:
    search = reports where the drug's generic name is our ingredient
    count  = group those reports by reaction term and count them
One request per ingredient gives us a ready-made top list.
"""
import json
import urllib.parse
import urllib.request
from datetime import datetime

API_URL = "https://api.fda.gov/drug/event.json"
TOP_N = 10

# These "reactions" describe how a drug was used, not a side effect.
# We skip them so the list in the report is meaningful.
NOT_A_SIDE_EFFECT = {
    "OFF LABEL USE", "DRUG INEFFECTIVE", "PRODUCT USE IN UNAPPROVED INDICATION",
    "INAPPROPRIATE SCHEDULE OF PRODUCT ADMINISTRATION", "PRODUCT USE ISSUE",
    "INTENTIONAL PRODUCT MISUSE", "INTENTIONAL PRODUCT USE ISSUE", "DRUG ABUSE",
    "INTENTIONAL OVERDOSE", "OVERDOSE", "TOXICITY TO VARIOUS AGENTS",
    "DRUG INTERACTION", "COMPLETED SUICIDE", "NO ADVERSE EVENT", "DEATH",
    "WRONG TECHNIQUE IN PRODUCT USAGE PROCESS", "PRODUCT DOSE OMISSION ISSUE",
    "EXPOSURE DURING PREGNANCY", "MATERNAL EXPOSURE DURING PREGNANCY",
}


def fetch_top_reactions(ingredient, limit=50):
    """Ask openFDA for the most reported reactions for one ingredient."""
    # Quotes make "calcium carbonate" one phrase instead of two words.
    search = f'patient.drug.openfda.generic_name:"{ingredient}"'
    query = urllib.parse.urlencode({
        "search": search,
        "count": "patient.reaction.reactionmeddrapt.exact",
        "limit": limit,
    })
    with urllib.request.urlopen(f"{API_URL}?{query}", timeout=30) as resp:
        data = json.load(resp)
    results = [r for r in data.get("results", []) if r["term"] not in NOT_A_SIDE_EFFECT]
    return results[:TOP_N]


def enrich(con):
    """Fetch reactions for every ingredient we do not have yet.

    Already fetched ingredients are skipped, so re-running the pipeline does
    not call the API again. If the API is down we just print a warning: the
    rest of the pipeline still works.
    """
    ingredients = [r[0] for r in con.execute(
        """SELECT DISTINCT ingredient_name FROM products
           WHERE ingredient_name NOT IN (SELECT ingredient_name FROM openfda_reactions)""")]
    for ingredient in ingredients:
        try:
            reactions = fetch_top_reactions(ingredient)
        except Exception as e:  # network error, API down, ...
            print(f"  ! openFDA request failed for {ingredient}: {e}")
            continue
        now = datetime.now().isoformat(timespec="seconds")
        for rank, r in enumerate(reactions, start=1):
            con.execute("INSERT INTO openfda_reactions VALUES (?, ?, ?, ?, ?) "
                        "ON CONFLICT (ingredient_name, reaction) DO UPDATE SET rank = excluded.rank, "
                        "report_count = excluded.report_count, fetched_at = excluded.fetched_at",
                        (ingredient, rank, r["term"].title(), r["count"], now))
        print(f"  openFDA: {ingredient}: {len(reactions)} reactions stored")
    return len(ingredients)
