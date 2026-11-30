"""OpenAlex: open catalogue of ~hundreds of millions of works. Our main discovery engine."""

from scholar_agent.config import get_settings
from scholar_agent.http import get_client
from scholar_agent.models import Paper

BASE = "https://api.openalex.org"
SELECT = ",".join([
    "id", "doi", "display_name", "publication_year", "authorships", "primary_location",
    "biblio", "cited_by_count", "is_retracted", "abstract_inverted_index", "referenced_works", "type",
])


def _params(extra: dict) -> dict:
    s = get_settings()
    p = {"mailto": s.contact_email, **extra}
    if s.openalex_api_key:
        p["api_key"] = s.openalex_api_key
    return p


def _abstract(inv: dict | None) -> str | None:
    """OpenAlex stores abstracts as {word: [positions]}. Rebuild the text."""
    if not inv:
        return None
    slots: dict[int, str] = {}
    for word, positions in inv.items():
        for pos in positions:
            slots[pos] = word
    return " ".join(slots[i] for i in sorted(slots))


def _to_paper(w: dict) -> Paper:
    authors = []
    for a in w.get("authorships", []):
        name = (a.get("author") or {}).get("display_name") or ""
        if name:
            parts = name.rsplit(" ", 1)
            authors.append(f"{parts[-1]}, {parts[0]}" if len(parts) == 2 and "," not in name else name)
    biblio = w.get("biblio") or {}
    first, last = biblio.get("first_page"), biblio.get("last_page")
    pages = f"{first}--{last}" if first and last else first
    source = ((w.get("primary_location") or {}).get("source") or {}).get("display_name")
    doi = (w.get("doi") or "").replace("https://doi.org/", "").lower() or None
    return Paper(
        title=w.get("display_name") or "",
        authors=authors,
        year=w.get("publication_year"),
        venue=source,
        doi=doi,
        volume=biblio.get("volume"),
        issue=biblio.get("issue"),
        pages=pages,
        abstract=_abstract(w.get("abstract_inverted_index")),
        citation_count=w.get("cited_by_count"),
        is_retracted=bool(w.get("is_retracted")),
        openalex_id=(w.get("id") or "").rsplit("/", 1)[-1] or None,
        kind=w.get("type"),
        source="openalex",
    )


def search(query: str, per_page: int = 25, from_year: int | None = None) -> list[Paper]:
    extra = {"search": query, "per_page": per_page, "select": SELECT}
    if from_year:
        extra["filter"] = f"from_publication_date:{from_year}-01-01"
    data = get_client().get_json(f"{BASE}/works", params=_params(extra))
    return [_to_paper(w) for w in (data or {}).get("results", [])]


def search_title(words: str, per_page: int = 10) -> list[Paper]:
    """Title search. `words` must be plain words (no commas or colons: they break filter syntax).
    Covers arXiv, ICML/PMLR, NeurIPS and JMLR papers that Crossref barely has."""
    data = get_client().get_json(f"{BASE}/works", params=_params(
        {"filter": f"title.search:{words}", "per_page": per_page, "select": SELECT}))
    return [_to_paper(w) for w in (data or {}).get("results", [])]


def get_by_doi(doi: str) -> Paper | None:
    data = get_client().get_json(f"{BASE}/works/doi:{doi}", params=_params({"select": SELECT}))
    return _to_paper(data) if data else None


def get_work_raw(openalex_id: str) -> dict | None:
    return get_client().get_json(f"{BASE}/works/{openalex_id}", params=_params({"select": SELECT}))


def references_of(openalex_id: str, limit: int = 25) -> list[Paper]:
    """Backward search: papers this work cites."""
    w = get_work_raw(openalex_id)
    ids = [r.rsplit("/", 1)[-1] for r in (w or {}).get("referenced_works", [])][:limit]
    if not ids:
        return []
    data = get_client().get_json(
        f"{BASE}/works", params=_params({"filter": "openalex:" + "|".join(ids), "per_page": limit, "select": SELECT})
    )
    return [_to_paper(x) for x in (data or {}).get("results", [])]


def cited_by(openalex_id: str, limit: int = 25) -> list[Paper]:
    """Forward search: newer papers that cite this work, most cited first."""
    data = get_client().get_json(
        f"{BASE}/works",
        params=_params({"filter": f"cites:{openalex_id}", "per_page": limit,
                        "sort": "cited_by_count:desc", "select": SELECT}),
    )
    return [_to_paper(x) for x in (data or {}).get("results", [])]