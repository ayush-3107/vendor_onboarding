import re
import unicodedata

from rapidfuzz import fuzz

LEGAL_SUFFIXES = {
    "pvt", "private", "ltd", "limited", "llc", "inc", "incorporated", "corp", "corporation",
    "gmbh", "ag", "kg", "plc", "llp", "co", "company", "ug", "pte", "sa", "bv", "nv",
}


def normalize(name: str | None) -> str:
    """Lowercase, strip accents/punctuation and legal-form suffixes so that
    'Acme Pvt. Ltd.' and 'ACME PRIVATE LIMITED' compare equal."""
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s.replace("&", " and "))
    return " ".join(t for t in s.split() if t not in LEGAL_SUFFIXES)


def similarity(a: str | None, b: str | None) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    return round(float(fuzz.token_sort_ratio(na, nb)), 1)
