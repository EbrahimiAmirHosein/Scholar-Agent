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
from scholar_agent.verification.verifier import verify_bib_file, verify_entry

mcp = MCPServer(
    "scholar-agent",
    instructions=(
        "Tools for finding real scholarly papers and verifying BibTeX against Crossref/OpenAlex. "
        "Only cite papers returned by these tools. Get BibTeX with get_bibtex; never write it yourself. "
        "verify_bib_file writes a corrected copy and never edits the original."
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
def verify_bib_file_tool(path: str) -> str:
    """Audit a .bib file. Writes <name>.corrected.bib and <name>.report.md beside it."""
    p = Path(path).expanduser().resolve()
    if p.suffix != ".bib" or not p.exists():
        return f"Not a .bib file: {path}"
    results = verify_bib_file(p)
    return json.dumps([{"key": r.key, "status": r.status.value, "retracted": r.retracted,
                        "changes": [c.field for c in r.changes], "note": r.note} for r in results])


def main():
    mcp.run()  # stdio transport: the client starts this process and talks over stdin/stdout


if __name__ == "__main__":
    main()