"""LangChain tools. Each wraps deterministic code and returns compact JSON the LLM can read."""

import functools
import json
import threading
from pathlib import Path

from langchain_core.tools import tool

from scholar_agent.bibtex_out import paper_to_bibtex, set_key, unique_key
from scholar_agent.config import get_settings
from scholar_agent.discovery.citation_graph import snowball
from scholar_agent.discovery.search import filter_relevant, multi_search
from scholar_agent.models import Paper
from scholar_agent.providers import openalex
from scholar_agent.verification.verifier import parse_bib_entries, parse_bib_string, verify_bib_file, verify_entry

# A local model has a small context window. Every tool result stays in the conversation,
# so keep each one short: few papers, short abstracts, no indentation in the JSON.
MAX_RESULTS = 12
MAX_ABSTRACT = 200


def _brief(p: Paper) -> dict:
    return {
        "title": p.title, "authors": p.authors[:3], "year": p.year, "doi": p.doi,
        "openalex_id": p.openalex_id, "citations": p.citation_count,
        "abstract": (p.abstract or "")[:MAX_ABSTRACT],
    }


def safe(fn):
    """If a tool fails (API down, bad record), return the error as text instead of crashing the run.
    The model reads the message and can retry or move on."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001 - we want every failure reported to the model
            return f"TOOL ERROR in {fn.__name__}: {type(e).__name__}: {str(e)[:300]}"
    return wrapper


def _dump(papers: list[Paper]) -> str:
    return json.dumps([_brief(p) for p in papers[:MAX_RESULTS]], separators=(",", ":"))


@tool
@safe
def search_papers(queries: list[str], per_query: int = 10, from_year: int | None = None) -> str:
    """Search OpenAlex and Semantic Scholar with several short keyword queries.
    Returns the top 12 real papers (title, authors, year, doi, openalex_id) ranked by fused relevance.
    Use 3-6 different queries that cover different aspects of the topic."""
    return _dump(multi_search(queries, per_query=per_query, from_year=from_year))


@tool
@safe
def expand_citation_graph(openalex_ids: list[str], topic: str, per_seed: int = 10,
                          from_year: int | None = None) -> str:
    """Given OpenAlex IDs (like 'W2919115771') of highly relevant papers, return up to 12 papers
    they cite or that cite them, keeping only papers that match `topic` (a short keyword
    description of what the user wants). Use this to find work keyword search missed."""
    seeds = [Paper(title="", openalex_id=i, source="openalex") for i in openalex_ids[:5]]
    return _dump(filter_relevant(snowball(seeds, per_seed=per_seed, from_year=from_year), [topic]))


_bib_lock = threading.Lock()


def save_bibtex(bib: str, doi: str) -> tuple[str, str, bool]:
    """Append one entry to the agent's .bib file unless that DOI is already there.
    Renames the key if another entry already uses it. Returns (path, key, newly_added).
    The model never copies BibTeX text: code writes the file."""
    path = get_settings().agent_bib_path
    with _bib_lock:  # tool calls run in parallel threads
        existing = parse_bib_entries(path.read_text(encoding="utf-8")) if path.exists() else []
        for e in existing:
            if (e.get("doi") or "").strip().lower() == doi.strip().lower():
                return str(path), e["ID"], False
        key = unique_key(parse_bib_string(bib)["ID"], {e["ID"] for e in existing})
        with path.open("a", encoding="utf-8") as f:
            f.write(set_key(bib, key) + "\n\n")
    return str(path), key, True


@tool
@safe
def get_bibtex(doi: str) -> str:
    """Fetch the official BibTeX for a DOI from doi.org and SAVE it to the references file.
    Returns the citation key and title. Never write or reprint BibTeX yourself."""
    p = openalex.get_by_doi(doi) or Paper(title="", doi=doi, source="user")
    bib = paper_to_bibtex(p)
    if not bib:
        return f"No BibTeX record found for DOI {doi}"
    entry = parse_bib_string(bib) or {}
    path, key, added = save_bibtex(bib, doi)
    state = "saved to" if added else "already in"
    return f"@{key} ({entry.get('title', p.title)}) {state} {path}"


@tool
@safe
def verify_reference(title: str, authors: str = "", year: str = "", doi: str = "") -> str:
    """Check whether one reference exists. Returns status (verified, corrected, ambiguous,
    not_found, doi_mismatch), retraction flag, the matched record and field corrections."""
    entry = {"ID": "query", "ENTRYTYPE": "article", "title": title}
    if authors:
        entry["author"] = authors
    if year:
        entry["year"] = year
    if doi:
        entry["doi"] = doi
    res, _ = verify_entry(entry)
    return res.model_dump_json(exclude_none=True)


@tool
@safe
def verify_bibtex_file(path: str) -> str:
    """Audit every entry of a .bib file. Writes <name>.corrected.bib and a report next to it.
    The original file is never modified. Returns a summary."""
    p = Path(path).expanduser()
    if not p.exists() or p.suffix != ".bib":
        return f"Not a .bib file: {path}"
    results = verify_bib_file(p)
    summary: dict[str, int] = {}
    for r in results:
        summary[r.status.value] = summary.get(r.status.value, 0) + 1
    flagged = [{"key": r.key, "status": r.status.value, "note": r.note, "warnings": r.warnings}
               for r in results if r.status.value not in ("verified", "corrected", "skipped")
               or r.retracted or r.warnings]
    return json.dumps({"summary": summary, "flagged": flagged,
                       "outputs": [str(p.with_suffix(".corrected.bib")), str(p.with_suffix(".report.md"))]})


ALL_TOOLS = [search_papers, expand_citation_graph, get_bibtex, verify_reference, verify_bibtex_file]