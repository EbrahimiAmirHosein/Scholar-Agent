"""Verify and correct .bib entries. No LLM involved: every decision is a rule you can read."""

import json
import re
from pathlib import Path

import bibtexparser
from bibtexparser.bibdatabase import BibDatabase, UndefinedString
from bibtexparser.bparser import BibTexParser
from bibtexparser.bwriter import BibTexWriter

from scholar_agent.config import get_settings
from scholar_agent.models import FieldChange, Paper, Status, VerificationResult
from scholar_agent.providers import crossref, openalex
from scholar_agent.verification.matching import family_names, match_score, normalize_title, title_score

# Fields we are allowed to overwrite. Anything else (notes, urls, keywords) is left alone.
CORE_FIELDS = ["title", "author", "journal", "booktitle", "year", "volume", "number", "pages", "doi", "publisher"]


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


def correct_entry(entry: dict, doi: str) -> tuple[dict, list[FieldChange]]:
    """Merge authoritative BibTeX (from the DOI) into the entry. Keeps ID, keeps non-core fields."""
    official_text = crossref.get_bibtex(doi)
    official = parse_bib_string(official_text) if official_text else None
    if not official:
        return entry, []
    new = dict(entry)
    changes: list[FieldChange] = []
    if official.get("ENTRYTYPE") and official["ENTRYTYPE"] != entry.get("ENTRYTYPE"):
        changes.append(FieldChange(field="ENTRYTYPE", old=entry.get("ENTRYTYPE"), new=official["ENTRYTYPE"]))
        new["ENTRYTYPE"] = official["ENTRYTYPE"]
    for f in CORE_FIELDS:
        if f in official and _clean(official[f]) != _clean(entry.get(f)):
            # Treat case/brace-only differences in titles as equal (keeps your {DNA} protection)
            if f == "title" and normalize_title(official[f]) == normalize_title(entry.get(f)):
                continue
            changes.append(FieldChange(field=f, old=entry.get(f), new=official[f]))
            new[f] = official[f]
    new["ID"] = entry["ID"]  # never change the citation key
    return new, changes


def verify_entry(entry: dict) -> tuple[VerificationResult, dict]:
    """Return (result, possibly-corrected entry)."""
    s = get_settings()
    key = entry["ID"]
    title = entry.get("title", "")
    authors = entry.get("author")
    year = entry.get("year")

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
    best_score, best = scored[0]
    close = [c for sc, c in scored[1:] if best_score - sc < 3 and sc >= s.title_match_strong]
    if best_score < s.title_match_strong or close:
        return VerificationResult(key=key, status=Status.AMBIGUOUS, match_score=best_score,
                                  candidates=[c for _, c in scored[:3]],
                                  note="Several or weak matches; please choose."), entry
    return _finish(key, entry, best, best_score)


def _finish(key: str, entry: dict, rec: Paper, score: float) -> tuple[VerificationResult, dict]:
    oa = openalex.get_by_doi(rec.doi) if rec.doi else None
    retracted = bool(oa and oa.is_retracted)
    new_entry, changes = correct_entry(entry, rec.doi) if rec.doi else (entry, [])
    status = Status.CORRECTED if changes else Status.VERIFIED
    return VerificationResult(key=key, status=status, retracted=retracted, match_score=score,
                              matched=rec, changes=changes,
                              note="RETRACTED - do not cite without discussion" if retracted else ""), new_entry


def verify_bib_text(text: str) -> tuple[list[VerificationResult], str]:
    """Audit BibTeX given as text (e.g. pasted). Returns (results, corrected BibTeX text)."""
    results, new_entries = [], []
    for entry in load_bib_text(text).entries:
        res, new = verify_entry(entry)
        results.append(res)
        new_entries.append(new)
    out_db = BibDatabase()
    out_db.entries = new_entries
    writer = BibTexWriter()
    writer.order_entries_by = None  # keep your original order
    return results, writer.write(out_db)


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


def render_report(results: list[VerificationResult]) -> str:
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status.value] = counts.get(r.status.value, 0) + 1
    lines = ["# Bibliography verification report", "",
             f"Total entries: {len(results)}", ""]
    lines += [f"- {k}: {v}" for k, v in sorted(counts.items())]
    lines += ["", "| Key | Status | Retracted | Details |", "| --- | --- | --- | --- |"]
    for r in results:
        details = "; ".join(f"{c.field}" for c in r.changes) or r.note
        lines.append(f"| {r.key} | {r.status.value} | {'yes' if r.retracted else ''} | {details} |")
    return "\n".join(lines) + "\n"