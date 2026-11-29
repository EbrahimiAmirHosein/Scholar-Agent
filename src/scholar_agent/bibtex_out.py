"""Turn found papers into BibTeX, always via the DOI (never written by the LLM)."""

import itertools
import re

from scholar_agent.models import Paper
from scholar_agent.providers import crossref
from scholar_agent.verification.matching import normalize_title
from scholar_agent.verification.verifier import parse_bib_string


def make_key(p: Paper) -> str:
    fam = re.sub(r"[^a-z0-9]", "", normalize_title(p.authors[0].split(",")[0])) if p.authors else ""
    # BibTeX keys must stay ASCII, even for non-Latin names and titles
    word = next((w for w in normalize_title(p.title).split() if len(w) > 3 and w.isascii()), "paper")
    fam = fam or "anon"
    return f"{fam}{p.year or ''}{word}"


def unique_key(key: str, taken: set[str]) -> str:
    """`key`, or `key` + b, c, ... (then 2, 3, ...) if a .bib file already uses it."""
    suffixes = itertools.chain("bcdefghijklmnopqrstuvwxyz", map(str, itertools.count(2)))
    return key if key not in taken else next(key + s for s in suffixes if key + s not in taken)


def set_key(bib: str, key: str) -> str:
    """Replace the citation key of one BibTeX entry."""
    return re.sub(r"^(\s*@\w+\{)[^,]*,", lambda m: f"{m.group(1)}{key},", bib.strip(), count=1)


def paper_to_bibtex(p: Paper, key: str | None = None) -> str | None:
    """Official BibTeX from doi.org, with a readable citation key. None if no DOI or no record."""
    if not p.doi:
        return None
    text = crossref.get_bibtex(p.doi)
    entry = parse_bib_string(text) if text else None
    if not entry:
        return None
    # Safety net: the record must be the one we asked for.
    got = (entry.get("doi") or "").lower()
    if got and got != p.doi.lower():
        raise ValueError(f"doi.org returned BibTeX for {got}, not {p.doi}")
    return set_key(text, key or make_key(p))