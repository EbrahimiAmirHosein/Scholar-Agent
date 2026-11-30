"""Deterministic matching: is this candidate record the same paper as the .bib entry?"""

import html
import re
import unicodedata

from rapidfuzz import fuzz

from scholar_agent.models import Paper

LATEX_ACCENT = re.compile(r"\\[`'^\"~=.]|\\[uvHckbdrt](?=[\s{])")       # \'a, \"o, \v{S}: drop the accent
LATEX_LETTER = re.compile(r"\\(aa|AA|ae|AE|oe|OE|ss|i|j|o|O|l|L)(?![a-zA-Z])\s*")  # \i, \o, \aa: keep the letter
LATEX_CMD = re.compile(r"\\[a-zA-Z]+\s*|[{}\\$]")
# Letters NFKD does not split into base letter + accent
FOLD = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d", "ı": "i", "å": "a"})


def normalize_title(t: str | None) -> str:
    """Lowercase, no LaTeX, no accents, no punctuation. Non-Latin scripts are kept:
    deleting them made a Cyrillic title about FastAPI equal to plain 'fastapi'."""
    if not t:
        return ""
    t = re.sub(r"<[^>]+>", " ", html.unescape(t))  # Crossref titles carry HTML: <i>TP53</i>, &amp;
    t = LATEX_CMD.sub("", LATEX_LETTER.sub(lambda m: {"aa": "a", "AA": "A"}.get(m[1], m[1]), LATEX_ACCENT.sub("", t)))
    t = unicodedata.normalize("NFKD", t.casefold().translate(FOLD))
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return re.sub(r"[\W_]+", " ", t).strip()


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


def same_person(a: str, b: str) -> bool:
    """Family names that are the same up to a typo or transliteration (Dosovitskij / Dosovitskiy)."""
    return a == b or fuzz.ratio(a, b) >= 85 or a in b.split() or b in a.split()


def missing_from(names: set[str], others: set[str]) -> set[str]:
    """The names in `names` that have no same_person() in `others`."""
    return {n for n in names if not any(same_person(n, o) for o in others)}


def title_score(a: str | None, b: str | None) -> float:
    return float(fuzz.token_sort_ratio(normalize_title(a), normalize_title(b)))


def match_score(entry_title: str, entry_authors: str | None, entry_year: str | None, cand: Paper) -> float:
    """0-100. Title dominates; authors and year add or subtract a little."""
    score = title_score(entry_title, cand.title)
    fams = family_names(entry_authors)
    if fams and cand.authors:
        overlap = len(fams & family_names(cand.authors)) / len(fams)
        # LLM-made titles often add or drop words ("Deep Learning Methods" vs "Deep learning").
        # If one title contains the other AND most authors agree, treat the title as a near match,
        # but only if the shorter title is most of the longer one: "Learning" is inside every title.
        a, b = normalize_title(entry_title).split(), normalize_title(cand.title).split()
        subset = fuzz.token_set_ratio(" ".join(a), " ".join(b))
        if subset >= 95 and overlap >= 0.5 and min(len(a), len(b)) >= 0.6 * max(len(a), len(b), 1):
            score = max(score, 90.0)
        score += 5 * overlap - 3 * (overlap == 0)
    if entry_year and cand.year:
        try:
            diff = abs(int(str(entry_year)[:4]) - cand.year)
            score += 2 if diff == 0 else (0 if diff == 1 else -5)
        except ValueError:
            pass
    return max(0.0, min(100.0, score))