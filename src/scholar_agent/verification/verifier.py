"""Verify and correct .bib entries. No LLM involved: every decision is a rule you can read."""

import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bibtexparser
from bibtexparser.bibdatabase import BibDatabase, UndefinedString
from bibtexparser.bparser import BibTexParser
from rapidfuzz import fuzz

from scholar_agent.config import get_settings
from scholar_agent.models import FieldChange, Paper, Status, VerificationResult
from scholar_agent.providers import arxiv, crossref, openalex
from scholar_agent.verification.citations import check_citations
from scholar_agent.verification.matching import (family_names, match_score, missing_from, normalize_title,
                                                  same_person, title_score)

# `, fieldname = bareword,` or `... = bareword}` at the start of a field (after a comma or newline)
BARE_VALUE = re.compile(r"((?:,|\n)\s*\w+\s*=\s*)([A-Za-z][\w-]*)(\s*[,}\n])")


def brace_bare_values(text: str) -> str:
    """Publishers emit bare macros like `month = sept` that bibtexparser doesn't know.
    Turn every bare word value into a braced string: `month = {sept}`."""
    return BARE_VALUE.sub(r"\1{\2}\3", text)


def _parse(text: str) -> BibDatabase:
    parser = BibTexParser(common_strings=True)
    parser.ignore_nonstandard_types = False
    return bibtexparser.loads(text, parser=parser)


def load_bib(path: str | Path) -> BibDatabase:
    return load_bib_text(Path(path).read_text(encoding="utf-8"))


def load_bib_text(text: str) -> BibDatabase:
    try:
        return _parse(text)
    except UndefinedString:
        # Your file uses a macro with no @string definition; keep it as plain text instead of failing.
        return _parse(brace_bare_values(text))


def parse_bib_entries(text: str) -> list[dict]:
    """All entries of a BibTeX string, tolerating bare macros like `month = sept`."""
    return _parse(brace_bare_values(text)).entries


def parse_bib_string(text: str) -> dict | None:
    """Parse BibTeX that came from an API. Returns None instead of raising on garbage."""
    try:
        entries = parse_bib_entries(text)
    except Exception:
        return None
    return entries[0] if entries else None


def _clean(v: str | None) -> str:
    return " ".join((v or "").replace("{", "").replace("}", "").split())


def _venue(entry: dict) -> str:
    return entry.get("journal") or entry.get("booktitle") or ""


def _find_candidates(entry: dict) -> list[Paper]:
    """Two Crossref searches, merged by DOI.
    1. query.bibliographic: best when the title is right.
    2. query.title + query.author: best when the title is wrong but the authors are right."""
    title = _clean(entry.get("title", ""))
    first_author = _clean(entry.get("author", "")).split(" and ")[0]
    query = " ".join(filter(None, [title, first_author, entry.get("year")]))
    cands = crossref.search_bibliographic(query, rows=10)
    if fams := family_names(entry.get("author")):
        cands += crossref.search_title_author(title, " ".join(sorted(fams)), rows=10)
    return _dedupe(cands)


def _dedupe(cands: list[Paper]) -> list[Paper]:
    seen, out = set(), []
    for c in cands:
        k = c.doi or normalize_title(c.title)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


# --- Which entries are checked, and how ---------------------------------------------------------

# Software, websites and datasets are not in Crossref. Searching for them only finds wrong papers.
NON_PAPER_TYPES = {"software", "online", "electronic", "www", "webpage", "manual", "dataset", "data"}
ARXIV_ID = re.compile(r"(?:arxiv[^0-9a-z]{0,12}|arxiv\.org/(?:abs|pdf)/)"
                      r"(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?", re.I)


def _is_non_paper(entry: dict) -> bool:
    if entry.get("doi"):
        return False
    kind = entry.get("ENTRYTYPE", "").lower()
    if kind == "misc":  # a @misc with a link is a web page, unless it is an arXiv preprint
        link = f"{entry.get('url', '')} {entry.get('howpublished', '')}".lower()
        return bool(link.strip()) and "arxiv" not in link and not entry.get("eprint")
    return kind in NON_PAPER_TYPES


def arxiv_id(entry: dict) -> str | None:
    """The arXiv ID an entry names (eprint, doi, journal, url, note ...), without version."""
    doi = (entry.get("doi") or "").lower()
    if doi.startswith("10.48550/arxiv."):
        return doi.removeprefix("10.48550/arxiv.")
    if entry.get("eprint") and "arxiv" in f"{entry.get('archiveprefix', '')}{entry.get('eprinttype', '')}".lower():
        return re.sub(r"v\d+$", "", entry["eprint"].strip())
    for f in ("journal", "booktitle", "url", "note", "howpublished", "volume", "eprint"):
        if m := ARXIV_ID.search(entry.get(f, "")):
            return m[1]
    return None


# --- Checks that need no lookup -----------------------------------------------------------------

PLACEHOLDER = re.compile(r"\b(YYYY|XXXX|TODO|TBD)\b")
EXPORT_JUNK = re.compile(r":\s*[A-Z][\w.\s-]{0,30}\bet al\.?\s*$|\[(PDF|HTML|CITATION|BOOK)\]", re.I)
KEY_NAME_YEAR = re.compile(r"([a-z]+)(\d{4})")


def _lint(entry: dict) -> list[str]:
    out = [f"{f} still has a placeholder: '{v}'" for f, v in entry.items()
           if f not in ("ID", "ENTRYTYPE") and PLACEHOLDER.search(v)]
    if EXPORT_JUNK.search(entry.get("title", "")):
        out.append(f"title: looks like leftover citation-manager text: '{entry['title']}'")
    return out + _key_warnings(entry)


def _key_warnings(entry: dict) -> list[str]:
    """Keys like `wang2023self` that don't fit their entry often mean the wrong paper was pasted."""
    m = KEY_NAME_YEAR.match(entry["ID"].lower())
    first = re.split(r"\s+and\s+", entry.get("author", "").strip())[0]
    if not m or not first or first.startswith("{") or ("," not in first and len(first.split()) >= 3):
        return []  # no surname+year key, or an organisation as author
    name, year = m[1], m[2]
    fams = {re.sub(r"[^a-z]", "", f) for f in family_names(entry.get("author"))} - {""}
    out = []
    in_title = name in re.sub(r"[^a-z0-9]", "", normalize_title(entry.get("title")))
    in_names = name in normalize_title(entry.get("author")).split()  # 'Dastjerdi, Mohammad Mahdi Heydari'
    if fams and not in_title and not in_names and not any(same_person(name, f) or f.startswith(name) or name.startswith(f) for f in fams):
        out.append(f"key: '{entry['ID']}' names '{name}', but no author has that name (first author: "
                   f"{first}). Is this the paper you meant under this key?")
    gap = _year_gap(year, entry.get("year"))
    if gap and gap > 1:
        out.append(f"key: '{entry['ID']}' says {year}, but the entry says {entry['year']}.")
    return out


def _year_gap(a, b) -> int | None:
    try:
        return abs(int(str(a)[:4]) - int(str(b)[:4]))
    except (TypeError, ValueError):
        return None


# --- Is a candidate record the same work? -------------------------------------------------------

BOOK_KINDS = {"book", "monograph", "edited-book", "reference-book", "book-set"}
PREPRINT_DOIS = ("10.1101/", "10.21203/", "10.2139/", "10.20944/", "10.31219/", "10.36227/", "10.22541/",
                 "10.48550/")
REVIEW_OF = re.compile(r"^(book review|review of|erratum|corrigendum|correction to|retraction|comment on|"
                       r"reply to|response to)\b")
VENUE_STOP = set("""proceedings proc of the on in and for a international intl conference conf annual
journal j ieee acm workshop symposium transactions trans letters""".split())


REPOSITORY = re.compile(r"\(.*universit.*\)|zenodo|repositor|\bhal\b|\borbi\b|pubmed central|europe pmc", re.I)


def _is_preprint(c: Paper) -> bool:
    return c.kind in ("posted-content", "preprint") or (c.doi or "").startswith(PREPRINT_DOIS)


def _venue_words(v: str) -> list[str]:
    return [w for w in normalize_title(v).split()
            if w not in VENUE_STOP and not w.isdigit() and not re.fullmatch(r"\d+(st|nd|rd|th)", w)]


def _venue_conflict(a: str, b: str) -> bool:
    """True only for clearly different venues. Abbreviations and acronyms are not conflicts:
    'Nat. Med.' = 'Nature Medicine', 'TPAMI' = 'IEEE Transactions on Pattern Analysis ...'."""
    wa, wb = _venue_words(a), _venue_words(b)
    if not wa or not wb or fuzz.token_set_ratio(" ".join(wa), " ".join(wb)) >= 60:
        return False
    for x, y in ((wa, wb), (wb, wa)):
        if all(any(t.startswith(w) for t in y) for w in x):  # every word abbreviates one of the other
            return False
        initials = "".join(w[0] for w in normalize_title(" ".join(y)).split() if w not in ("of", "the", "and", "on", "in", "for", "a"))
        if any(len(w) >= 3 and w in initials for w in x):
            return False
    return True


def _different_work(entry: dict, c: Paper) -> tuple[str, str]:
    """(kind, reason) why `c` is NOT the entry's work, even with a good title score. ("", "") if none.
    kind 'none' means: treat the entry as not found; 'other' means: ambiguous, a human decides."""
    title, year, venue = entry.get("title", ""), entry.get("year"), _venue(entry)
    mine, theirs = family_names(entry.get("author")), family_names(c.authors)
    same_title = normalize_title(title) == normalize_title(c.title)
    if mine and theirs and missing_from(mine, theirs) == mine:
        if same_title:
            return "none", (f"A record with this title exists ('{c.title}', {c.year}), "
                            f"but it shares no author with your entry.")
        return "none", f"No record of this work found. The closest, '{c.title}', is by other authors."
    if REVIEW_OF.match(normalize_title(c.title)) and not REVIEW_OF.match(normalize_title(title)):
        return "other", f"The closest record is a review, erratum or comment about this work, not the work: '{c.title}'."
    if entry.get("ENTRYTYPE", "").lower() == "book" and c.kind and c.kind not in BOOK_KINDS:
        return "other", f"Your entry is a book, but the closest record is a {c.kind.replace('-', ' ')}: '{c.title}'."
    if not same_title and theirs and missing_from(mine, theirs):
        return "other", f"'{c.title}' has a different title and other authors: probably a related but different work."
    gap = _year_gap(year, c.year)
    if gap is not None and gap > 1:
        if not c.venue:
            return "none", f"No reliable record found. The closest, '{c.title}' ({c.year}), has no venue and another year."
        return "other", (f"Title and authors match a {c.year} record ({c.venue}), but your entry says {year}: "
                         f"probably a reprint or another version. Not changed.")
    if c.kind != "book-chapter" and not _is_preprint(c) and not REPOSITORY.search(c.venue or "") \
            and _venue_conflict(venue, c.venue or ""):  # a preprint server or repository is not a venue
        return "other", (f"Same title, but the record is in '{c.venue}' and your entry says '{venue}': "
                         f"probably another version of the work. Not changed.")
    return "", ""


def _rank(entry: dict, score: float, c: Paper) -> tuple:
    """Prefer the exact title, the same year, the published version (not a preprint), the same first
    page and volume, then score."""
    page, their_page = _pages(entry.get("pages")).split("--")[0], _pages(c.pages).split("--")[0]
    vol = _clean(entry.get("volume"))
    same_place = page == their_page if page and their_page else bool(vol) and vol == _clean(c.volume)
    return (normalize_title(c.title) == normalize_title(entry.get("title")),
            _year_gap(entry.get("year"), c.year) == 0, not _is_preprint(c), same_place, score)


def _score(entry: dict, cands: list[Paper]) -> list[tuple[float, Paper]]:
    for c in cands:
        c.score = round(match_score(entry.get("title", ""), entry.get("author"), entry.get("year"), c), 1)
    return sorted(((c.score, c) for c in cands), key=lambda x: -x[0])


NOT_FOUND_NOTE = ("No matching record in Crossref, OpenAlex or arXiv. Books, theses, software and very new or "
                  "unindexed work often end up here: check it by hand.")


def _decide(entry: dict, scored: list[tuple[float, Paper]]) -> tuple[VerificationResult, dict]:
    s, key = get_settings(), entry["ID"]
    if not scored or scored[0][0] < s.title_match_weak:
        return VerificationResult(key=key, status=Status.NOT_FOUND, candidates=[c for _, c in scored[:3]],
                                  note=NOT_FOUND_NOTE), entry
    same = [(sc, c) for sc, c in scored if not _different_work(entry, c)[0]]
    if not same:
        kind, reason = _different_work(entry, scored[0][1])
        return VerificationResult(key=key, status=Status.NOT_FOUND if kind == "none" else Status.AMBIGUOUS,
                                  match_score=scored[0][0], candidates=[c for _, c in scored[:3]], note=reason), entry
    same.sort(key=lambda x: _rank(entry, *x), reverse=True)
    best_score, best = same[0]
    tie = _rank(entry, best_score, best)[:4]
    close = [c for sc, c in same[1:]
             if _rank(entry, sc, c)[:4] == tie and best_score - sc < 3 and sc >= s.title_match_strong]
    if best_score < s.title_match_strong or close:
        return VerificationResult(key=key, status=Status.AMBIGUOUS, match_score=best_score,
                                  candidates=[c for _, c in same[:3]],
                                  note="Several equally good records; please choose." if close
                                  else "Only a weak match; please check."), entry
    return _finish(entry, best, best_score)


# --- What may be corrected ----------------------------------------------------------------------
# Only content errors are fixed. Spelling of the same thing (case, dashes, accents, initials,
# publisher legal names, entry type) is left exactly as you wrote it. Authors are never rewritten.

HTML_TO_TEX = [(re.compile(r"<(i|em|italic)>(.*?)</\1>", re.S), r"\\textit{\2}"),
               (re.compile(r"<(b|strong|bold)>(.*?)</\1>", re.S), r"\\textbf{\2}"),
               (re.compile(r"<sup>(.*?)</sup>", re.S), r"\\textsuperscript{\1}"),
               (re.compile(r"<sub>(.*?)</sub>", re.S), r"\\textsubscript{\1}")]


def _tex(v: str) -> str:
    """Publisher value -> safe BibTeX value: HTML/JATS markup to LaTeX, entities decoded,
    spaces collapsed, LaTeX specials escaped."""
    v = re.sub(r"<(/?)jats:", r"<\1", v)
    for pattern, repl in HTML_TO_TEX:
        v = pattern.sub(repl, v)
    v = html.unescape(re.sub(r"<[^>]+>", "", v))
    return re.sub(r"(?<!\\)([&%#_])", r"\\\1", " ".join(v.split()))


def _pages(v: str | None) -> str:
    return re.sub(r"\s*[-\u2010-\u2015]+\s*", "--", (v or "").strip())


def _venue_differs(a: str, b: str) -> bool:
    return fuzz.token_set_ratio(normalize_title(a), normalize_title(b)) < 50


def _author_warnings(entry: dict, rec: Paper) -> list[str]:
    mine, theirs = family_names(entry.get("author")), family_names(rec.authors)
    if not mine or not theirs:
        return []
    names = "; ".join(rec.authors[:6]) + (" ..." if len(rec.authors) > 6 else "")
    # A surname found anywhere in the record's names is present: "Chen, Yang" vs "Yang, Chen"
    tokens = set(normalize_title(" ".join(rec.authors)).split())
    if (extra := {m for m in missing_from(mine, theirs) if m not in tokens}) and len(rec.authors) >= len(mine):
        return [f"author: {', '.join(sorted(extra))} not in the record's author list ({names}). Kept yours."]
    if extra or re.search(r"\band\s+others\s*$", entry.get("author", "")) or not (gone := missing_from(theirs, mine)):
        return []
    if len(mine) == 1 and len(rec.authors) >= 3:
        return [f"author: only 1 of {len(rec.authors)} authors is listed; the list looks truncated "
                f"(record: {names})."]
    return [f"author: the record also lists {', '.join(sorted(gone))} (record: {names}). Kept yours."]


def _record_warnings(entry: dict, rec: Paper) -> list[str]:
    """For records without official BibTeX (arXiv, OpenAlex without DOI): report, never change."""
    out = []
    if rec.title and normalize_title(rec.title) != normalize_title(entry.get("title")):
        out.append(f"title: the record says '{rec.title}'; kept yours.")
    gap = _year_gap(entry.get("year"), rec.year)
    if gap:
        out.append(f"year: the {rec.source} record says {rec.year}; kept your {entry.get('year')}.")
    return out


def _corrections(entry: dict, official: dict) -> tuple[list[FieldChange], list[str]]:
    """(changes to apply, things that differ but are left for you to decide)."""
    changes, warnings = [], []
    kind = entry.get("ENTRYTYPE", "").lower()

    def change(f, new):
        changes.append(FieldChange(field=f, old=entry.get(f), new=new))

    if not entry.get("doi") and official.get("doi"):
        change("doi", official["doi"].lower())

    if (t := official.get("title")) and normalize_title(t) != normalize_title(entry.get("title")):
        change("title", _tex(t))

    if (a := official.get("author")) and not family_names(entry.get("author")):
        change("author", _tex(a))  # only fill a missing list; differences are warnings (keeps accents, Jr, LaTeX)

    if y := official.get("year"):
        gap = _year_gap(entry.get("year"), y)
        if not entry.get("year"):
            change("year", y)
        elif gap and gap > 1:
            change("year", y)
        elif gap == 1:
            warnings.append(f"year: the publisher's record says {y} (often the online-first year); "
                            f"kept your {entry['year']}.")

    for f in ("volume", "number"):
        if (v := official.get(f)) and _clean(v) != _clean(entry.get(f)):
            change(f, _tex(v))

    if theirs := _pages(official.get("pages")):
        mine = _pages(entry.get("pages"))
        mine_first, theirs_first = mine.split("--")[0], theirs.split("--")[0]
        placeholder = theirs_first == "1" and mine_first not in ("", "1") or re.fullmatch(r"(\d+)--\1", theirs)
        if not mine and not placeholder:
            change("pages", theirs)
        elif mine and mine != theirs and not placeholder and theirs != mine_first:
            if mine_first == theirs_first and "--" in theirs:
                change("pages", theirs)  # same first page: a truncated or wrong last page
            else:
                warnings.append(f"pages: the publisher's record says {theirs}; kept your {entry['pages']}.")

    venue = official.get("journal") or official.get("booktitle")
    if venue and kind == "article":
        if not entry.get("journal"):
            change("journal", _tex(venue))
        elif official.get("journal") and official.get("ENTRYTYPE") == "article" \
                and _venue_differs(entry["journal"], venue):
            change("journal", _tex(venue))
    elif official.get("booktitle") and kind in ("inproceedings", "conference", "incollection") \
            and not entry.get("booktitle"):
        change("booktitle", _tex(official["booktitle"]))
    return changes, warnings


def _result(entry: dict, rec: Paper, score: float | None, changes: list[FieldChange], warnings: list[str],
            retracted: bool = False) -> tuple[VerificationResult, dict]:
    status = (Status.CORRECTED if any(c.field != "doi" for c in changes)
              else Status.DOI_ADDED if changes else Status.VERIFIED)
    return VerificationResult(key=entry["ID"], status=status, retracted=retracted, match_score=score,
                              matched=rec, changes=changes, warnings=warnings,
                              note="RETRACTED - do not cite without discussion" if retracted else ""), \
        {**entry, **{c.field: c.new for c in changes}}


PREPRINT_VENUE = re.compile(r"arxiv|biorxiv|medrxiv|preprint|\bcorr\b|ssrn|research square", re.I)


def _cites_preprint(entry: dict) -> bool:
    return not _venue(entry) or bool(PREPRINT_VENUE.search(_venue(entry)))


def _finish(entry: dict, rec: Paper, score: float) -> tuple[VerificationResult, dict]:
    if _is_preprint(rec) and not _cites_preprint(entry):
        # Only the preprint was found (OpenAlex often merges a NeurIPS/ICML paper with its arXiv copy).
        # It confirms the work exists, but its DOI must not go on an entry that cites the venue.
        res, new = _result(entry, rec, score, [], _author_warnings(entry, rec))
        res.note = f"Confirmed through its preprint ({rec.doi}); no DOI added because your entry cites '{_venue(entry)}'."
        return res, new
    if rec.source == "openalex":
        retracted = rec.is_retracted
    else:
        oa = openalex.get_by_doi(rec.doi) if rec.doi else None
        retracted = bool(oa and oa.is_retracted)
    official_text = crossref.get_bibtex(rec.doi) if rec.doi else None
    official = parse_bib_string(official_text) if official_text else None
    if official:
        changes, warnings = _corrections(entry, official)
    else:  # no BibTeX from doi.org: the DOI may not even resolve (ACM's 10.5555/...), so never add it
        changes, warnings = [], _record_warnings(entry, rec)
    return _result(entry, rec, score, changes, _author_warnings(entry, rec) + warnings, retracted)


def _finish_arxiv(entry: dict, rec: Paper, published_doi: str | None) -> tuple[VerificationResult, dict]:
    # The arXiv DOI only belongs on an entry that cites the preprint, not one that cites a venue.
    changes = ([FieldChange(field="doi", old=None, new=rec.doi)]
               if not entry.get("doi") and _cites_preprint(entry) else [])
    warnings = _author_warnings(entry, rec) + _record_warnings(entry, rec)
    if published_doi:
        warnings.append(f"A published version of this preprint exists (doi {published_doi}). Consider citing it.")
    return _result(entry, rec, 100.0, changes, warnings)


def verify_entry(entry: dict) -> tuple[VerificationResult, dict]:
    """Return (result, possibly-corrected entry). A failed lookup never stops the whole file."""
    try:
        res, new = _verify(entry)
    except Exception as e:  # noqa: BLE001 - network/rate-limit errors become a per-entry status
        res, new = VerificationResult(key=entry["ID"], status=Status.ERROR,
                                      note=f"Not checked: lookup failed ({type(e).__name__}: {str(e)[:120]}). "
                                           f"Run again later."), entry
    res.warnings += _lint(entry)
    return res, new


def _verify(entry: dict) -> tuple[VerificationResult, dict]:
    s = get_settings()
    key, title = entry["ID"], entry.get("title", "")

    if _is_non_paper(entry):
        return VerificationResult(key=key, status=Status.SKIPPED,
                                  note="Software, website or dataset: not in the DOI registry, so not checked."), entry

    # 1. Entry has a DOI: check that the DOI really points at this paper.
    doi = (entry.get("doi") or "").strip().lower().removeprefix("https://doi.org/")
    if doi and not doi.startswith("10.48550/"):  # arXiv DOIs are DataCite, not Crossref: step 2
        rec = crossref.get_by_doi(doi)
        if rec and title_score(title, rec.title) >= s.title_match_weak:
            return _finish(entry, rec, match_score(title, entry.get("author"), entry.get("year"), rec))
        if rec:
            return VerificationResult(key=key, status=Status.DOI_MISMATCH, matched=rec,
                                      note=f"DOI {doi} belongs to '{rec.title}'"), entry
        # DOI not registered: fall through to a search

    # 2. Entry names an arXiv ID: arXiv is the authority for it.
    if aid := arxiv_id(entry):
        if got := arxiv.get_by_id(aid):
            rec, published = got
            if title_score(title, rec.title) >= s.title_match_weak:
                return _finish_arxiv(entry, rec, published)
            return VerificationResult(key=key, status=Status.DOI_MISMATCH, matched=rec,
                                      note=f"arXiv:{aid} belongs to '{rec.title}'"), entry

    # 3. Search Crossref; if that finds nothing usable, add OpenAlex (arXiv, PMLR, NeurIPS, JMLR ...).
    cands = _find_candidates(entry)
    res, new = _decide(entry, _score(entry, cands))
    if res.status in (Status.NOT_FOUND, Status.AMBIGUOUS) and (words := normalize_title(title)):
        res2, new2 = _decide(entry, _score(entry, _dedupe(cands + openalex.search_title(words))))
        if res2.status not in (Status.NOT_FOUND, Status.AMBIGUOUS) or res.status == Status.NOT_FOUND:
            return res2, new2
    return res, new


# --- Writing the corrected file: edit only the changed values in YOUR text ---------------------

FIELD_NAME = re.compile(r"\s*([A-Za-z][\w\-:.]*)\s*=\s*")


def _value_end(text: str, i: int) -> int:
    """End index of the BibTeX value starting at text[i]: {braced}, "quoted" or bare."""
    if text[i] in "{\"":
        depth = 0
        for j in range(i, len(text)):
            ch = text[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0 and text[i] == "{":
                    return j + 1
            elif ch == '"' and j > i and depth == 0:
                return j + 1
        return len(text)
    m = re.compile(r"[^,}\s#]+").match(text, i)
    return m.end() if m else i


def _patch_entry(text: str, key: str, changes: list[FieldChange]) -> str | None:
    """`text` with this entry's changed fields replaced (and new ones appended); everything else
    byte-identical. None if the entry can't be located."""
    m = re.search(r"@\s*\w+\s*\{\s*" + re.escape(key) + r"\s*,", text)
    if not m:
        return None
    start, end = m.start(), _value_end(text, text.index("{", m.start()))
    block, todo = text[start:end], {c.field: c.new for c in changes}
    spans, i = [], m.end() - start
    while fm := FIELD_NAME.match(block, i):
        j = _value_end(block, fm.end())
        while (cat := re.compile(r"\s*#\s*").match(block, j)) and cat.end() < len(block):  # a # b
            j = _value_end(block, cat.end())
        spans.append((fm[1].lower(), fm.end(), j))
        i = re.compile(r"\s*,?").match(block, j).end()
    for name, s, e in sorted(spans, key=lambda x: -x[1]):
        if name in todo:
            block = block[:s] + "{" + todo.pop(name) + "}" + block[e:]
    if todo:  # fields the entry did not have yet (e.g. a DOI) go right after the key: a one-line diff
        indent = (re.search(r"\n([ \t]+)\S", block) or [None, "  "])[1]
        head = m.end() - start
        block = block[:head] + "".join(f"\n{indent}{f} = {{{v}}}," for f, v in todo.items()) + block[head:]
    return text[:start] + block + text[end:]


def verify_bib_text(text: str) -> tuple[list[VerificationResult], str]:
    """Audit BibTeX given as text (e.g. pasted). Returns (results, corrected BibTeX text).
    The corrected text is your text with only the changed values edited."""
    entries = load_bib_text(text).entries
    # Lookups are network-bound. Crossref allows 3 concurrent requests in its polite pool; stay below.
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [res for res, _ in pool.map(verify_entry, entries)]
    for r in results:
        if r.changes:
            patched = _patch_entry(text, r.key, r.changes)
            if patched is None:
                r.warnings.append("Could not locate this entry in the file; the changes above were NOT written.")
            else:
                text = patched
    return results, text


def verify_bib_file(path: str | Path, out_dir: str | Path | None = None,
                    tex: str | Path | None = None) -> list[VerificationResult]:
    """Audit a whole .bib. Writes <name>.corrected.bib, <name>.report.json and <name>.report.md
    into `out_dir` (default: next to the .bib). With `tex` (a .tex file or a folder of them), the
    report also lists cited keys missing from the .bib and entries that are never cited."""
    path = Path(path)
    out_dir = Path(out_dir) if out_dir else path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    results, corrected = verify_bib_text(path.read_text(encoding="utf-8"))
    cites = check_citations([r.key for r in results], tex) if tex else None
    stem = path.stem
    (out_dir / f"{stem}.corrected.bib").write_text(corrected, encoding="utf-8")
    (out_dir / f"{stem}.report.json").write_text(json.dumps(
        {"entries": [r.model_dump(mode="json") for r in results], "citations": cites}, indent=2), encoding="utf-8")
    (out_dir / f"{stem}.report.md").write_text(render_report(results, cites), encoding="utf-8")
    return results


def _counts(results: list[VerificationResult]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status.value] = counts.get(r.status.value, 0) + 1
    return dict(sorted(counts.items()))


def _cut(v: str | None, n: int = 160) -> str | None:
    return v if not v or len(v) <= n else v[:n] + "..."


def summarize(results: list[VerificationResult], citations: dict | None = None) -> dict:
    """Compact summary for an assistant's context: counts, what changed (old -> new), what needs a
    human, and warnings. DOI-only entries are just counted. Full details stay in the report files."""
    def cand(c: Paper) -> dict:
        return {"title": _cut(c.title, 120), "year": c.year, "venue": _cut(c.venue, 60), "doi": c.doi}
    return {
        "counts": _counts(results),
        "corrected": [{"key": r.key, "changes": [{"field": c.field, "old": _cut(c.old), "new": _cut(c.new)}
                                                 for c in r.changes]}
                      for r in results if r.status == Status.CORRECTED],
        "needs_attention": [{"key": r.key, "status": r.status.value, "note": r.note,
                             "candidates": [cand(c) for c in r.candidates[:2]]}
                            for r in results if r.status in (Status.AMBIGUOUS, Status.NOT_FOUND, Status.DOI_MISMATCH,
                                                             Status.ERROR)
                            or r.retracted],
        "warnings": {r.key: [_cut(w, 240) for w in r.warnings] for r in results if r.warnings},
        **({"citations": citations} if citations else {}),
    }


def _md(v: str | None) -> str:
    return "(empty)" if not v else "`" + v.replace("`", "'") + "`"


def _cand_md(c: Paper) -> str:
    return f"{c.title} ({c.year or '?'}, {c.venue or 'no venue'}) doi:{c.doi or '-'} score {c.score}"


def render_report(results: list[VerificationResult], citations: dict | None = None) -> str:
    lines = ["# Bibliography verification report", "", f"Total entries: {len(results)}", ""]
    lines += [f"- {k}: {v}" for k, v in _counts(results).items()]
    lines += ["", "`doi_added` = the entry was right and only its DOI was added. `corrected` = other fields "
              "were fixed. Warnings are differences that were noticed but NOT applied.", "",
              "| Key | Status | Retracted | Details |", "| --- | --- | --- | --- |"]
    for r in results:
        parts = [", ".join(c.field for c in r.changes) and "changed: " + ", ".join(c.field for c in r.changes),
                 r.warnings and f"{len(r.warnings)} warning(s)", r.note]
        details = "; ".join(p for p in parts if p).replace("|", "\\|")
        lines.append(f"| {r.key} | {r.status.value} | {'yes' if r.retracted else ''} | {details} |")
    if corrected := [r for r in results if r.status == Status.CORRECTED]:
        lines += ["", "## Corrections written to the corrected file", ""]
        for r in corrected:
            lines.append(f"### {r.key}")
            lines += [f"- **{c.field}**: {_md(c.old)} → {_md(c.new)}" for c in r.changes]
            lines.append("")
    if added := [r for r in results if r.status == Status.DOI_ADDED]:
        lines += ["", "## DOIs added (nothing else changed)", ""]
        lines += [f"- **{r.key}**: {r.changes[0].new}" for r in added]
    if choose := [r for r in results if r.status in (Status.AMBIGUOUS, Status.NOT_FOUND, Status.DOI_MISMATCH,
                                                     Status.ERROR)]:
        lines += ["", "## Needs your decision (nothing was changed)", ""]
        for r in choose:
            lines.append(f"### {r.key} ({r.status.value})")
            lines.append(r.note)
            lines += [f"- candidate: {_cand_md(c)}" for c in ([r.matched] if r.matched else []) + r.candidates[:3]]
            lines.append("")
    if warned := [r for r in results if r.warnings]:
        lines += ["", "## Warnings (nothing was changed; please check)", ""]
        lines += [f"- **{r.key}**: {w}" for r in warned for w in r.warnings]
    if citations:
        lines += ["", "## Citations in your LaTeX", "",
                  f"{citations['cited']} keys cited in {len(citations['tex_files'])} .tex file(s)."]
        lines += [f"- **missing from the .bib**: `{k}` (cited at {', '.join(w[:3])})"
                  + (f"; did you mean `{citations['missing_case_only'][k]}`?" if k in citations['missing_case_only'] else "")
                  for k, w in citations["missing"].items()]
        lines += [f"- never cited: `{k}`" for k in citations["unused"]]
    return "\n".join(lines) + "\n"
