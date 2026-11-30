"""Crossref: the DOI registry. Our source of truth for bibliographic fields and BibTeX."""

from urllib.parse import quote

from scholar_agent.config import get_settings
from scholar_agent.http import get_client
from scholar_agent.models import Paper

BASE = "https://api.crossref.org"


def _to_paper(item: dict) -> Paper:
    authors = [
        f"{a.get('family', '')}, {a.get('given', '')}".strip(", ")
        for a in item.get("author", [])
        if a.get("family") or a.get("given")
    ]
    date_parts = (item.get("issued") or {}).get("date-parts") or [[None]]
    year = date_parts[0][0] if date_parts and date_parts[0] else None
    return Paper(
        # the subtitle is a separate field: '"Why Should I Trust You?"' + 'Explaining the Predictions ...'
        title=": ".join(filter(None, [(item.get("title") or [""])[0], (item.get("subtitle") or [""])[0]])),
        authors=authors,
        year=year,
        venue=(item.get("container-title") or [None])[0],
        doi=(item.get("DOI") or "").lower() or None,
        volume=item.get("volume"),
        issue=item.get("issue"),
        pages=item.get("page"),
        citation_count=item.get("is-referenced-by-count"),
        kind=item.get("type"),
        source="crossref",
    )


def _params(extra: dict) -> dict:
    return {"mailto": get_settings().contact_email, **extra}


def search_bibliographic(text: str, rows: int = 5) -> list[Paper]:
    """Free-text search: pass a title (optionally + authors/year). Best for matching references."""
    data = get_client().get_json(f"{BASE}/works", params=_params({"query.bibliographic": text, "rows": rows}))
    if not data:
        return []
    return [_to_paper(it) for it in data["message"]["items"] if it.get("title")]


def search_title_author(title: str, authors: str, rows: int = 10) -> list[Paper]:
    """Fielded search: title words + author names searched separately.
    Finds the right paper even when an LLM garbled the title (e.g. added 'Methods')."""
    data = get_client().get_json(
        f"{BASE}/works", params=_params({"query.title": title, "query.author": authors, "rows": rows})
    )
    if not data:
        return []
    return [_to_paper(it) for it in data["message"]["items"] if it.get("title")]


def get_by_doi(doi: str) -> Paper | None:
    data = get_client().get_json(f"{BASE}/works/{quote(doi, safe='')}", params=_params({}))
    return _to_paper(data["message"]) if data else None


def get_bibtex(doi: str) -> str | None:
    """Ask doi.org for BibTeX via content negotiation. The publisher's own metadata."""
    return get_client().get_text(
        f"https://doi.org/{doi}", headers={"Accept": "application/x-bibtex; charset=utf-8"}
    )