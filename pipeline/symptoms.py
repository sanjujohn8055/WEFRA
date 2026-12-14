"""Group the symptoms people mention in flagged comments into named symptoms.

Used only by the report, to compare "what people say" with "what openFDA
reports". Each symptom has German and English words (regular expressions).
A comment can mention more than one symptom.
"""
import re

SYMPTOMS = {
    "Dry mouth": r"trocken\w*\s+mund|dry\s+mouth|wüste|desert",
    "Dizziness": r"schwindel|dizz",
    "Nausea": r"übel|nause|\bsick\b|erbrech|vomit",
    "Headache": r"kopfschmerz|headache",
    "Drowsiness / grogginess": r"benommen|groggy|hangover|\bkater\b|drowsy|müde|tired",
    "Racing heart": r"herzrasen|heart\s+(was\s+)?racing|palpitation",
    "Constipation": r"verstopf|constipat",
    "Bloating / cramps": r"blähung|bloat|krämpf|cramp",
    "Diarrhoea": r"durchfall|diarrh",
    "Metallic taste": r"metall",
    "Burning skin": r"brannte|gebrannt|brennt(?!\s+es\s+wieder)|\bburn(ed|t|s|ing)?\b(?!.*\b(back|again)\b)",
    "Rash / redness": r"ausschlag|rash|\brot\b|\bred\b|rötung|pünktchen|spots|flecken",
    "Swelling": r"geschwollen|swollen|swelling|schwellung",
    "Blisters": r"bläschen|blister",
    "Thinner skin": r"dünner|thinner",
}
_COMPILED = {name: re.compile(pattern, re.IGNORECASE) for name, pattern in SYMPTOMS.items()}


def symptoms_in(text):
    """Return the list of symptom names mentioned in a text."""
    return [name for name, rx in _COMPILED.items() if rx.search(text)]
