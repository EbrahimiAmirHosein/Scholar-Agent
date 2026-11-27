"""LangChain tools. Each wraps deterministic code and returns compact JSON the LLM can read."""

import json
from pathlib import Path

from langchain_core.tools import tool

from scholar_agent.bibtex_out import paper_to_bibtex
from scholar_agent.discovery.citation_graph import snowball
from scholar_agent.discovery.search import multi_search
from scholar_agent.models import Paper
from scholar_agent.providers import openalex
from scholar_agent.verification.verifier import verify_bib_file, verify_entry

MAX_ABSTRACT = 400


def _brief(p: Paper) -> dict:
    return {
        "title": p.title, "authors": p.authors[:4], "year": p.year, "venue": p.venue, "doi": p.doi,
        "openalex_id": p.openalex_id, "citations": p.citation_count,
        "abstract": (p.abstract or "")[:MAX_ABSTRACT],
    }


@tool
def search_papers(queries: list[str], per_query: int = 10, from_year: int | None = None) -> str:
    """Search OpenAlex and Semantic Scholar with several short keyword queries.
    Returns real papers (title, authors, year, venue, doi, openalex_id) ranked by fused relevance.
    Use 3-6 different queries that cover different aspects of the topic."""
    papers = multi_search(queries, per_query=per_query, from_year=from_year)[:25]
    return json.dumps([_brief(p) for p in papers])


@tool
def expand_citation_graph(openalex_ids: list[str], per_seed: int = 10) -> str:
    """Given OpenAlex IDs (like 'W2919115771') of highly relevant papers, return papers they cite
    and papers that cite them. Use this to find work keyword search missed."""
    seeds = [Paper(title="", openalex_id=i, source="openalex") for i in openalex_ids[:5]]
    return json.dumps([_brief(p) for p in snowball(seeds, per_seed=per_seed)[:25]])


@tool
def get_bibtex(doi: str) -> str:
    """Get the official BibTeX for a DOI from doi.org. Never write BibTeX yourself; always use this."""
    p = openalex.get_by_doi(doi) or Paper(title="", doi=doi, source="user")
    return paper_to_bibtex(p) or f"No BibTeX record found for DOI {doi}"


@tool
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
    flagged = [{"key": r.key, "status": r.status.value, "note": r.note}
               for r in results if r.status.value not in ("verified", "corrected") or r.retracted]
    return json.dumps({"summary": summary, "flagged": flagged,
                       "outputs": [str(p.with_suffix(".corrected.bib")), str(p.with_suffix(".report.md"))]})


ALL_TOOLS = [search_papers, expand_citation_graph, get_bibtex, verify_reference, verify_bibtex_file]