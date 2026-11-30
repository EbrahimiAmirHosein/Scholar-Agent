"""MCP server: exposes the same deterministic engine to Claude Code, Codex, or any MCP client.

The client's own model does the reasoning; this server only provides verified data.
"""

import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from scholar_agent.bibtex_out import paper_to_bibtex
from scholar_agent.discovery.citation_graph import snowball
from scholar_agent.discovery.search import filter_relevant, multi_search
from scholar_agent.models import Paper
from scholar_agent.providers import openalex
from scholar_agent.verification.citations import check_citations as _check_citations
from scholar_agent.verification.verifier import load_bib, summarize, verify_bib_file, verify_bib_text, verify_entry

mcp = MCPServer(
    "scholar-agent",
    instructions=(
        "Tools for finding real scholarly papers and verifying references against Crossref/OpenAlex. "
        "Only cite papers returned by these tools. Get BibTeX with get_bibtex; never write it yourself. "
        "When the user gives references: pasted BibTeX -> verify_bibtex; a .bib file -> verify_bib_file "
        "(writes a corrected copy, never edits the original); plain-text citations (APA, IEEE, a list) -> "
        "split them yourself and call verify_reference for each, then get_bibtex on each found DOI. "
        "If the user has a LaTeX paper, pass its .tex file or folder as `tex` to verify_bib_file (or use "
        "check_citations alone, offline) to find cited keys missing from the .bib and unused entries. "
        "Always keep the user's citation keys. Show the user every correction (old -> new), every "
        "needs_attention entry with its candidates, and every warning: warnings are differences the tool "
        "deliberately did NOT apply. 'doi_added' = entry was right, only the DOI was added. 'skipped' = "
        "software/website, not checked. not_found is not proof a reference is fake. No API keys are needed."
    ),
)


def _brief(p: Paper) -> dict:
    return {"title": p.title, "authors": p.authors[:4], "year": p.year, "venue": p.venue,
            "doi": p.doi, "openalex_id": p.openalex_id, "citations": p.citation_count,
            "abstract": (p.abstract or "")[:400]}


@mcp.tool()
def search_papers(queries: list[str], per_query: int = 10, from_year: int | None = None) -> str:
    """Search OpenAlex + Semantic Scholar with several keyword queries; returns ranked real papers."""
    return json.dumps([_brief(p) for p in multi_search(queries, per_query, from_year)[:30]])


@mcp.tool()
def expand_citation_graph(openalex_ids: list[str], topic: str, per_seed: int = 10,
                          from_year: int | None = None) -> str:
    """Papers cited by, and citing, the given OpenAlex works (e.g. 'W2919115771'),
    filtered to those matching `topic` (short keywords) and published from `from_year` on."""
    seeds = [Paper(title="", openalex_id=i, source="openalex") for i in openalex_ids[:5]]
    found = filter_relevant(snowball(seeds, per_seed, from_year), [topic])
    return json.dumps([_brief(p) for p in found[:30]])


@mcp.tool()
def get_bibtex(doi: str) -> str:
    """Official BibTeX for a DOI (doi.org content negotiation)."""
    p = openalex.get_by_doi(doi) or Paper(title="", doi=doi, source="user")
    return paper_to_bibtex(p) or f"No BibTeX record found for DOI {doi}"


@mcp.tool()
def verify_reference(title: str, authors: str = "", year: str = "", doi: str = "") -> str:
    """Check one reference: verified / corrected / ambiguous / not_found / doi_mismatch + retraction."""
    entry = {"ID": "query", "ENTRYTYPE": "article", "title": title,
             **({"author": authors} if authors else {}), **({"year": year} if year else {}),
             **({"doi": doi} if doi else {})}
    res, _ = verify_entry(entry)
    return res.model_dump_json(exclude_none=True)


@mcp.tool(name="verify_bib_file")
def verify_bib_file_tool(path: str, out_dir: str = "", tex: str = "") -> str:
    """Audit a .bib file. Writes <name>.corrected.bib and <name>.report.md (+ .json) into `out_dir`
    (default: beside the .bib; pass a folder outside the user's repository to keep it clean).
    `tex`: optional .tex file or folder, to cross-check \\cite keys. Returns a compact summary;
    full details are in the report."""
    p = Path(path).expanduser().resolve()
    if p.suffix != ".bib" or not p.exists():
        return f"Not a .bib file: {path}"
    out = Path(out_dir).expanduser().resolve() if out_dir else p.parent
    results = verify_bib_file(p, out, tex or None)
    cites = _check_citations([r.key for r in results], tex) if tex else None
    return json.dumps({**summarize(results, cites),
                       "files": {"corrected": str(out / f"{p.stem}.corrected.bib"),
                                 "report": str(out / f"{p.stem}.report.md")}})


@mcp.tool()
def check_citations(bib_path: str, tex: str) -> str:
    """Offline and instant: \\cite keys in `tex` (a .tex file or a folder of them) that are missing
    from the .bib, and .bib entries that are never cited."""
    return json.dumps(_check_citations([e["ID"] for e in load_bib(Path(bib_path).expanduser()).entries], tex))


@mcp.tool()
def verify_bibtex(bibtex: str) -> str:
    """Audit BibTeX pasted by the user (one or many entries). Returns each entry's status and the
    corrected BibTeX (same keys, wrong fields fixed from the official record). Writes no files."""
    results, corrected = verify_bib_text(bibtex)
    return json.dumps({**summarize(results), "corrected_bibtex": corrected})


def main():
    mcp.run()  # stdio transport: the client starts this process and talks over stdin/stdout


if __name__ == "__main__":
    main()