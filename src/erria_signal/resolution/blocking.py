"""Candidate generation ("blocking") for entity resolution.

The LLM makes the final match decision, but sending every mention against
every registry entry is O(n*m) in tokens and money. Blocking cheaply
shortlists plausible candidates:

* exact normalized-name equality (legal suffixes stripped),
* token overlap,
* character similarity (difflib) above a low recall-oriented threshold.

Thresholds here are deliberately loose — blocking must not lose true
matches; precision is the adjudicator's job.
"""

from __future__ import annotations

import difflib
import re

from ..models import CanonicalCompany

_LEGAL_SUFFIXES = {
    "a/s", "as", "aps", "ltd", "ltd.", "limited", "pte", "jsc", "co", "co.",
    "inc", "inc.", "gmbh", "llc", "plc", "corp", "corp.", "company", "group",
}
_PUNCT_RE = re.compile(r"[^\w\s/]")

SIMILARITY_FLOOR = 0.45


def normalize_company_name(name: str) -> str:
    cleaned = _PUNCT_RE.sub(" ", name.lower())
    tokens = [t for t in cleaned.split() if t not in _LEGAL_SUFFIXES]
    return " ".join(tokens)


def _token_overlap(a: str, b: str) -> float:
    ta, tb = set(a.split()), set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def candidates_for(
    mention: str, registry: list[CanonicalCompany], limit: int = 5
) -> list[tuple[CanonicalCompany, float]]:
    """Return up to ``limit`` candidates scored by cheap similarity."""
    mention_norm = normalize_company_name(mention)
    scored: list[tuple[CanonicalCompany, float]] = []
    for company in registry:
        names = [company.name, *company.aliases]
        best = 0.0
        for name in names:
            norm = normalize_company_name(name)
            if norm == mention_norm:
                best = 1.0
                break
            char_sim = difflib.SequenceMatcher(None, mention_norm, norm).ratio()
            best = max(best, char_sim, _token_overlap(mention_norm, norm) * 0.9)
        if best >= SIMILARITY_FLOOR:
            scored.append((company, best))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[:limit]
