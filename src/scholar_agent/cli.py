"""Command line: `scholar verify refs.bib`, `scholar find "abstract..."`, `scholar ask "..."`."""

from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

app = typer.Typer(help="Find real references and verify BibTeX with open scholarly data.")
console = Console()


@app.command()
def verify(bib: Path, out_dir: Path | None = None, tex: Path | None = None):
    """Audit a .bib file and write a corrected copy + report (no LLM needed).
    --tex: a .tex file or folder, to also list missing and unused citation keys."""
    from scholar_agent.verification.verifier import verify_bib_file

    results = verify_bib_file(bib, out_dir, tex)
    t = Table("Key", "Status", "Retracted", "Changed", "Warnings / note")
    for r in results:
        t.add_row(r.key, r.status.value, "YES" if r.retracted else "",
                  ", ".join(c.field for c in r.changes), " ".join(r.warnings + [r.note]).strip())
    console.print(t)
    console.print(f"Wrote {bib.stem}.corrected.bib and {bib.stem}.report.md (old -> new for every change)")


@app.command("cite-check")
def cite_check(bib: Path, tex: Path):
    """Offline: \\cite keys missing from the .bib, and .bib entries never cited."""
    from scholar_agent.verification.citations import check_citations
    from scholar_agent.verification.verifier import load_bib

    r = check_citations([e["ID"] for e in load_bib(bib).entries], tex)
    console.print(f"{r['cited']} keys cited in {len(r['tex_files'])} .tex file(s)")
    for k, where in r["missing"].items():
        hint = f" (did you mean {r['missing_case_only'][k]}?)" if k in r["missing_case_only"] else ""
        console.print(f"[red]missing[/red] {k}  cited at {', '.join(where[:3])}{hint}")
    for k in r["unused"]:
        console.print(f"[yellow]never cited[/yellow] {k}")


@app.command()
def find(text: str, n: int = 20, from_year: int | None = None, out: Path = Path("new_references.bib"),
         expand: bool = True):
    """Find papers for a topic or abstract. Uses the LLM only to write search queries."""
    from scholar_agent.bibtex_out import make_key, paper_to_bibtex, unique_key
    from scholar_agent.discovery.citation_graph import snowball
    from scholar_agent.discovery.search import filter_relevant, multi_search, rrf_fuse

    if expand:
        try:
            from scholar_agent.agent.query_expansion import expand_queries
        except ImportError:
            raise typer.BadParameter("query expansion needs the 'agent' extra "
                                     "(pip install 'scholar-agent[agent]'), or pass --no-expand")
        plan = expand_queries(text)
        console.print(f"[bold]Queries:[/bold] {plan.queries}")
        queries = plan.queries
    else:
        queries = [text]

    papers = multi_search(queries, from_year=from_year)
    seeds = papers[:3]
    expanded = snowball(seeds, per_seed=10, from_year=from_year)
    # Drop off-topic papers (generic references of the seeds) BEFORE cutting to n.
    candidates = rrf_fuse([papers, expanded])
    papers = filter_relevant(candidates, queries + [text])[:n]
    console.print(f"Kept {len(papers)} of {len(candidates)} candidates after the relevance filter")

    entries, taken = [], set()
    t = Table("#", "Year", "Title", "DOI")
    for i, p in enumerate(papers, 1):
        t.add_row(str(i), str(p.year or ""), p.title[:80], p.doi or "-")
        key = unique_key(make_key(p), taken)
        try:
            bib = paper_to_bibtex(p, key)
        except ValueError as e:  # DOI mismatch: skip rather than save a wrong record
            console.print(f"[red]Skipped {p.doi}: {e}[/red]")
            bib = None
        if bib:
            entries.append(bib)
            taken.add(key)
    console.print(t)
    out.write_text("\n\n".join(entries) + "\n", encoding="utf-8")
    console.print(f"Wrote {len(entries)} verified entries to {out} ({len(papers) - len(entries)} had no DOI record)")


@app.command()
def ask(question: str):
    """Talk to the LangChain agent (local Ollama model)."""
    try:
        from scholar_agent.agent.graph import run_once
    except ImportError:
        raise typer.BadParameter("`scholar ask` needs the 'agent' extra: pip install 'scholar-agent[agent]'")

    console.print(run_once(question))


if __name__ == "__main__":
    app()