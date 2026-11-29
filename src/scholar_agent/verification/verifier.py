"""Verify and correct .bib entries. No LLM involved: every decision is a rule you can read."""

import html
import json
import re
from pathlib import Path

import bibtexparser
from bibtexparser.bibdatabase import BibDatabase, UndefinedString
from bibtexparser.bparser import BibTexParser
from rapidfuzz import fuzz

from scholar_agent.config import get_settings
from scholar_agent.models import FieldChange, Paper, Status, VerificationResult
from scholar_agent.providers import crossref, openalex
from scholar_agent.verification.matching import family_names, match_score, normalize_title, title_score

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
    seen, out = set(), []
    for c in cands:
        k = c.doi or normalize_title(c.title)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


# --- Which entries are checked at all ---------------------------------------------------------

# Software, websites and datasets are not in Crossref. Searching for them only finds wrong papers.
NON_PAPER_TYPES = {"software", "online", "electronic", "www", "webpage", "manual", "dataset", "data"}
PLACEHOLDER = re.compile(r"\b(YYYY|XXXX|TODO|TBD)\b")


def _is_non_paper(entry: dict) -> bool:
    if entry.get("doi"):
        return False
    kind = entry.get("ENTRYTYPE", "").lower()
    if kind == "misc":  # a @misc with a link is a web page, unless it is an arXiv preprint
        link = f"{entry.get('url', '')} {entry.get('howpublished', '')}".lower()
        return bool(link.strip()) and "arxiv" not in link and not entry.get("eprint")
    return kind in NON_PAPER_TYPES


def _placeholders(entry: dict) -> list[str]:
    return [f"{f} still has a placeholder: '{v}'" for f, v in entry.items()
            if f not in ("ID", "ENTRYTYPE") and PLACEHOLDER.search(v)]


def _year_gap(a, b) -> int | None:
    try:
        return abs(int(str(a)[:4]) - int(str(b)[:4]))
    except (TypeError, ValueError):
        return None


def _different_work(authors: str | None, year: str | None, cand: Paper) -> str:
    """Why `cand` is probably NOT the work in the entry, even with the same title ("" if no reason)."""
    fams = family_names(authors)
    if fams and cand.authors and not fams & family_names(cand.authors):
        return f"A record titled '{cand.title}' exists, but it shares no author with your entry."
    gap = _year_gap(year, cand.year)
    if gap is not None and gap > 1:
        return (f"Title and authors match a {cand.year} record ({cand.venue or 'unknown venue'}), "
                f"but your entry says {year}: probably a reprint or another version. Not changed.")
    return ""


# --- What may be corrected ---------------------------------------------------------------------
# Only content errors are fixed. Spelling of the same thing (case, dashes, accents, initials,
# publisher legal names, entry type) is left exactly as you wrote it.

def _tex(v: str) -> str:
    """Publisher value -> safe BibTeX value: HTML entities decoded, spaces collapsed, & escaped."""
    return re.sub(r"(?<!\\)&", r"\\&", " ".join(html.unescape(v).split()))


def _pages(v: str | None) -> str:
    return re.sub(r"\s*[-‐-―]+\s*", "--", (v or "").strip())


def _authors_differ(mine: str | None, theirs: str) -> bool:
    a, b = family_names(mine), family_names(theirs)
    if not a:
        return bool(b)
    if re.search(r"\band\s+others\s*$", mine or ""):  # truncated list: yours must be a subset
        return not a <= b
    return a != b  # same people in another order is not an error (Crossref order is sometimes wrong)


def _venue_differs(a: str, b: str) -> bool:
    return fuzz.token_set_ratio(normalize_title(a), normalize_title(b)) < 50


def _corrections(entry: dict, official: dict) -> tuple[list[FieldChange], list[str]]:
    """(changes to apply, things that differ but are left for you to decide)."""
    changes, warnings = [], []
    kind = entry.get("ENTRYTYPE", "").lower()

    def change(f, new):
        changes.append(FieldChange(field=f, old=entry.get(f), new=new))

    if not entry.get("doi") and official.get("doi"):
        change("doi", official["doi"])

    if (t := official.get("title")) and normalize_title(t) != normalize_title(entry.get("title")):
        change("title", _tex(t))

    if (a := official.get("author")) and _authors_differ(entry.get("author"), a):
        change("author", _tex(a))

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
                change("pages", theirs)  # same first page, different last page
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


def correct_entry(entry: dict, doi: str) -> tuple[dict, list[FieldChange], list[str]]:
    """Fix content errors from the authoritative BibTeX (from the DOI). Keeps the key, the entry
    type and every field it does not need to change. Returns (entry, changes, warnings)."""
    official_text = crossref.get_bibtex(doi)
    official = parse_bib_string(official_text) if official_text else None
    if not official:
        return entry, [], []
    changes, warnings = _corrections(entry, official)
    return {**entry, **{c.field: c.new for c in changes}}, changes, warnings


def verify_entry(entry: dict) -> tuple[VerificationResult, dict]:
    """Return (result, possibly-corrected entry)."""
    res, new = _verify(entry)
    res.warnings += _placeholders(entry)
    return res, new


def _verify(entry: dict) -> tuple[VerificationResult, dict]:
    s = get_settings()
    key = entry["ID"]
    title = entry.get("title", "")
    authors = entry.get("author")
    year = entry.get("year")

    if _is_non_paper(entry):
        return VerificationResult(key=key, status=Status.SKIPPED,
                                  note="Software, website or dataset: not in the DOI registry, so not checked."), entry

    # 1. Entry has a DOI: check that the DOI really points at this paper.
    if doi := (entry.get("doi") or "").strip().lower().removeprefix("https://doi.org/"):
        rec = crossref.get_by_doi(doi)
        if rec and title_score(title, rec.title) >= s.title_match_weak:
            return _finish(key, entry, rec, match_score(title, authors, year, rec))
        if rec:
            res = VerificationResult(key=key, status=Status.DOI_MISMATCH, matched=rec,
                                     note=f"DOI {doi} belongs to '{rec.title}'")
            return res, entry
        # DOI not registered: fall through to a title search

    # 2. Search by title (+ first author + year) and score the candidates.
    cands = _find_candidates(entry)
    scored = sorted(((match_score(title, authors, year, c), c) for c in cands), key=lambda x: -x[0])
    if not scored or scored[0][0] < s.title_match_weak:
        return VerificationResult(key=key, status=Status.NOT_FOUND, candidates=[c for _, c in scored[:3]],
                                  note="No reliable record. Could be unindexed, very new, a thesis, or fabricated."), entry
    # A good title score is not enough: same title with other authors, or another year, is another work.
    same = [(sc, c) for sc, c in scored if not _different_work(authors, year, c)]
    best_score, best = same[0] if same else scored[0]
    close = [c for sc, c in same[1:] if best_score - sc < 3 and sc >= s.title_match_strong]
    if not same or best_score < s.title_match_strong or close:
        return VerificationResult(key=key, status=Status.AMBIGUOUS, match_score=best_score,
                                  candidates=[c for _, c in scored[:3]],
                                  note=_different_work(authors, year, scored[0][1])
                                  or "Several or weak matches; please choose."), entry
    return _finish(key, entry, best, best_score)


def _finish(key: str, entry: dict, rec: Paper, score: float) -> tuple[VerificationResult, dict]:
    oa = openalex.get_by_doi(rec.doi) if rec.doi else None
    retracted = bool(oa and oa.is_retracted)
    new_entry, changes, warnings = correct_entry(entry, rec.doi) if rec.doi else (entry, [], [])
    status = Status.CORRECTED if changes else Status.VERIFIED
    return VerificationResult(key=key, status=status, retracted=retracted, match_score=score,
                              matched=rec, changes=changes, warnings=warnings,
                              note="RETRACTED - do not cite without discussion" if retracted else ""), new_entry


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
    results = [verify_entry(e)[0] for e in load_bib_text(text).entries]
    for r in results:
        if r.changes:
            patched = _patch_entry(text, r.key, r.changes)
            if patched is None:
                r.warnings.append("Could not locate this entry in the file; the changes above were NOT written.")
            else:
                text = patched
    return results, text


def verify_bib_file(path: str | Path, out_dir: str | Path | None = None) -> list[VerificationResult]:
    """Audit a whole .bib. Writes <name>.corrected.bib, <name>.report.json, <name>.report.md."""
    path = Path(path)
    out_dir = Path(out_dir) if out_dir else path.parent
    results, corrected = verify_bib_text(path.read_text(encoding="utf-8"))
    stem = path.stem
    (out_dir / f"{stem}.corrected.bib").write_text(corrected, encoding="utf-8")
    (out_dir / f"{stem}.report.json").write_text(
        json.dumps([r.model_dump(mode="json") for r in results], indent=2), encoding="utf-8")
    (out_dir / f"{stem}.report.md").write_text(render_report(results), encoding="utf-8")
    return results


def _md(v: str | None) -> str:
    return "(empty)" if not v else "`" + v.replace("`", "'") + "`"


def render_report(results: list[VerificationResult]) -> str:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status.value] = counts.get(r.status.value, 0) + 1
    lines = ["# Bibliography verification report", "",
             f"Total entries: {len(results)}", ""]
    lines += [f"- {k}: {v}" for k, v in sorted(counts.items())]
    lines += ["", "| Key | Status | Retracted | Details |", "| --- | --- | --- | --- |"]
    for r in results:
        parts = [", ".join(c.field for c in r.changes) and "changed: " + ", ".join(c.field for c in r.changes),
                 r.warnings and f"{len(r.warnings)} warning(s)", r.note]
        details = "; ".join(p for p in parts if p).replace("|", "\\|")
        lines.append(f"| {r.key} | {r.status.value} | {'yes' if r.retracted else ''} | {details} |")
    if changed := [r for r in results if r.changes]:
        lines += ["", "## Changes written to the corrected file", ""]
        for r in changed:
            lines.append(f"### {r.key}")
            lines += [f"- **{c.field}**: {_md(c.old)} → {_md(c.new)}" for c in r.changes]
            lines.append("")
    if warned := [r for r in results if r.warnings]:
        lines += ["", "## Warnings (nothing was changed; please check)", ""]
        lines += [f"- **{r.key}**: {w}" for r in warned for w in r.warnings]
    return "\n".join(lines) + "\n"
