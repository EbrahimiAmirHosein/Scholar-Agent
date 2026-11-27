"""Deterministic matching: is this candidate record the same paper as the .bib entry?"""

import re
import unicodedata

from rapidfuzz import fuzz

from scholar_agent.models import Paper

LATEX_CMD = re.compile(r"\\[a-zA-Z]+\s*|[{}\\$]")


def normalize_title(t: str | None) -> str:
    if not t:
        return ""
    t = LATEX_CMD.sub("", t)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-z0-9 ]+", " ", t.lower())
    return re.sub(r"\s+", " ", t).strip()


def family_names(authors: list[str] | str | None) -> set[str]:
    """Accepts ['LeCun, Yann', ...] or a BibTeX 'LeCun, Yann and Bengio, Yoshua'."""
    if not authors:
        return set()
    if isinstance(authors, str):
        authors = [a.strip() for a in re.split(r"\s+and\s+", authors) if a.strip()]
    out = set()
    for a in authors:
        fam = a.split(",")[0] if "," in a else a.split()[-1]
        fam = normalize_title(fam)
        if fam and fam != "others":
            out.add(fam)
    return out


def title_score(a: str | None, b: str | None) -> float:
    return float(fuzz.token_sort_ratio(normalize_title(a), normalize_title(b)))


def match_score(entry_title: str, entry_authors: str | None, entry_year: str | None, cand: Paper) -> float:
    """0-100. Title dominates; authors and year add or subtract a little."""
    score = title_score(entry_title, cand.title)
    fams = family_names(entry_authors)
    if fams and cand.authors:
        overlap = len(fams & family_names(cand.authors)) / len(fams)
        # LLM-made titles often add or drop words ("Deep Learning Methods" vs "Deep learning").
        # If one title contains the other AND most authors agree, treat the title as a near match.
        subset = fuzz.token_set_ratio(normalize_title(entry_title), normalize_title(cand.title))
        if subset >= 95 and overlap >= 0.5:
            score = max(score, 90.0)
        score += 5 * overlap - 3 * (overlap == 0)
    if entry_year and cand.year:
        try:
            diff = abs(int(str(entry_year)[:4]) - cand.year)
            score += 2 if diff == 0 else (0 if diff == 1 else -5)
        except ValueError:
            pass
    return max(0.0, min(100.0, score))