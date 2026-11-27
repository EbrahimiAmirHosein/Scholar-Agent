"""Semantic Scholar: second search engine + paper recommendations."""

from scholar_agent.config import get_settings
from scholar_agent.http import get_client
from scholar_agent.models import Paper

GRAPH = "https://api.semanticscholar.org/graph/v1"
RECS = "https://api.semanticscholar.org/recommendations/v1"
FIELDS = "title,year,authors,venue,externalIds,citationCount,abstract"


def _headers() -> dict:
    key = get_settings().s2_api_key
    return {"x-api-key": key} if key else {}


def _to_paper(p: dict) -> Paper:
    authors = []
    for a in p.get("authors") or []:
        name = a.get("name") or ""
        parts = name.rsplit(" ", 1)
        authors.append(f"{parts[-1]}, {parts[0]}" if len(parts) == 2 else name)
    ext = p.get("externalIds") or {}
    return Paper(
        title=p.get("title") or "",
        authors=authors,
        year=p.get("year"),
        venue=p.get("venue") or None,
        doi=(ext.get("DOI") or "").lower() or None,
        abstract=p.get("abstract"),
        citation_count=p.get("citationCount"),
        s2_id=p.get("paperId"),
        source="semantic_scholar",
    )


def search(query: str, limit: int = 20, from_year: int | None = None) -> list[Paper]:
    params = {"query": query, "limit": limit, "fields": FIELDS}
    if from_year:
        params["year"] = f"{from_year}-"  # S2 syntax: "2018-" = 2018 or later
    data = get_client().get_json(f"{GRAPH}/paper/search", params=params, headers=_headers())
    return [_to_paper(p) for p in (data or {}).get("data", []) if p.get("title")]


def recommend(doi: str, limit: int = 20) -> list[Paper]:
    """Papers similar to the one with this DOI."""
    data = get_client().get_json(
        f"{RECS}/papers/forpaper/DOI:{doi}", params={"limit": limit, "fields": FIELDS}, headers=_headers()
    )
    return [_to_paper(p) for p in (data or {}).get("recommendedPapers", []) if p.get("title")]