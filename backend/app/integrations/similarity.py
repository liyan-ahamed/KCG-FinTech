"""String similarity for deterministic baselines. Uses RapidFuzz when installed, otherwise
difflib from the standard library; `BACKEND` reports which one produced a score."""

import re
from difflib import SequenceMatcher

try:  # pragma: no cover - depends on the optional package
    from rapidfuzz import fuzz as _fuzz
    BACKEND = "rapidfuzz"
except ImportError:  # pragma: no cover
    _fuzz = None
    BACKEND = "difflib"

_STOPWORDS = {"PVT", "PRIVATE", "LTD", "LIMITED", "LLP", "CO", "COMPANY", "THE", "AND", "INC",
              "UPI", "NEFT", "RTGS", "IMPS", "TRANSFER", "PAYMENT", "BY", "TO", "FROM", "CR",
              "DR", "INB", "MB", "IB", "REF", "TXN"}


def alnum(value: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def tokens(value: str | None) -> list[str]:
    return [t for t in re.split(r"[^A-Z0-9]+", (value or "").upper())
            if t and t not in _STOPWORDS]


def ratio(a: str, b: str) -> float:
    """0..1 similarity of two whole strings."""
    if not a or not b:
        return 0.0
    if _fuzz is not None:
        return _fuzz.ratio(a, b) / 100
    return SequenceMatcher(None, a, b).ratio()


def partial_ratio(needle: str, haystack: str) -> float:
    """0..1 best alignment of the shorter string inside the longer one."""
    if not needle or not haystack:
        return 0.0
    if _fuzz is not None:
        return _fuzz.partial_ratio(needle, haystack) / 100
    short, long = sorted((needle, haystack), key=len)
    if short in long:
        return 1.0
    best = 0.0
    for start in range(max(len(long) - len(short), 0) + 1):
        best = max(best, SequenceMatcher(None, short, long[start:start + len(short)]).ratio())
    return best


def name_similarity(name: str, text: str) -> float:
    """Share of a party name's meaningful tokens found (fuzzily) in a bank narration."""
    name_tokens = [t for t in tokens(name) if len(t) > 2]
    text_tokens = tokens(text)
    if not name_tokens or not text_tokens:
        return 0.0
    hits = 0.0
    for token in name_tokens:
        hits += max((ratio(token, other) for other in text_tokens), default=0.0)
    return hits / len(name_tokens)
