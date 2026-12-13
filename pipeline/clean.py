"""Small cleaning functions. Each one takes one messy value and returns a clean one.

They are pure functions (no database, no files), which makes them easy to
test and easy to explain one by one.
"""
import hashlib
import html
import re
from datetime import datetime, timezone

# ---------------------------------------------------------------- dates

# The exports use 6 different date formats. We try them one by one.
# Note on 'MM/DD/YYYY': we checked the data. The first number is never above
# 12 but the second often is (e.g. 12/31/2025), so it is month/day (US style).
_DATE_FORMATS = [
    "%Y-%m-%d %H:%M:%S",   # 2026-05-25 20:33:00
    "%Y-%m-%dT%H:%M:%SZ",  # 2026-01-04T18:49:00Z
    "%Y-%m-%d %H:%M",      # 2025-10-20 17:03   (posts)
    "%d.%m.%Y %H:%M",      # 11.08.2026 17:52   (German style)
    "%m/%d/%Y %I:%M %p",   # 12/31/2025 02:16 PM (US style)
    "%Y-%m-%d",            # 2025-09-15
    "%d.%m.%Y",            # 01.12.2025
]


def parse_datetime(value):
    """Turn any of the known date formats into 'YYYY-MM-DD HH:MM:SS'.

    Returns None for empty values. Raises ValueError for unknown formats,
    so a new format in a future delivery is noticed instead of silently lost.
    """
    value = (value or "").strip()
    if not value:
        return None
    if value.isdigit() and len(value) == 10:          # Unix timestamp, e.g. 1772068860
        dt = datetime.fromtimestamp(int(value), tz=timezone.utc).replace(tzinfo=None)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    raise ValueError(f"Unknown date format: {value!r}")


def parse_date(value):
    """Like parse_datetime, but only keeps the day: 'YYYY-MM-DD'."""
    full = parse_datetime(value)
    return full[:10] if full else None


# ---------------------------------------------------------------- numbers

def parse_int(value):
    """'86.073' -> 86073, '25.000' -> 25000, '' -> None.

    In German exports a dot is a thousands separator. None of these columns
    (impressions, likes, budget) can have decimals, so we simply remove dots
    and commas.
    """
    value = (value or "").strip()
    if not value:
        return None
    return int(value.replace(".", "").replace(",", ""))


# ---------------------------------------------------------------- ids and labels

def normalize_product_id(value):
    """'P1' -> 'P01'. All other product ids use two digits."""
    m = re.fullmatch(r"P(\d+)", value.strip().upper())
    return f"P{int(m.group(1)):02d}" if m else value.strip()


_PLATFORMS = {
    "facebook": "Facebook", "fb": "Facebook",
    "instagram": "Instagram", "insta": "Instagram", "ig": "Instagram",
    "youtube": "YouTube", "yt": "YouTube",
    "tiktok": "TikTok",
}


def normalize_platform(value):
    """'FB' / 'facebook' -> 'Facebook', 'IG' / 'Insta' -> 'Instagram', ..."""
    key = (value or "").strip().lower()
    return _PLATFORMS.get(key, value.strip())


def ingredient_name(active_ingredient):
    """'Diphenhydramine HCl 50 mg' -> 'diphenhydramine'.

    openFDA searches by generic name, so we drop the dose ('50 mg', '1%')
    and the salt ('HCl'), which are not part of the generic name.
    """
    text = active_ingredient.lower()
    text = re.sub(r"\d+([.,]\d+)?\s*(mg|g|ml|%)", " ", text)  # remove dose
    text = re.sub(r"\b(hcl|hydrochloride)\b", " ", text)       # remove salt
    return " ".join(text.split())


# ---------------------------------------------------------------- comment text

_EMPTY_MARKERS = {"", "null", "n/a", "na", "none", "nan", "-"}


def clean_text(value):
    """Decode HTML entities ('&lt;3' -> '<3') and trim spaces/newlines.

    Placeholder values like 'NULL' or 'n/a' become an empty string.
    """
    text = html.unescape(value or "").strip()
    text = re.sub(r"\s+", " ", text)            # collapse newlines / double spaces
    return "" if text.lower() in _EMPTY_MARKERS else text


def text_hash(text):
    """Short fingerprint of a text. Same text -> same hash."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
