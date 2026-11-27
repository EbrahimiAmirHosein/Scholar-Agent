"""Multi-source search, deduplication and rank fusion."""

from scholar_agent.models import Paper
from scholar_agent.providers import openalex, semantic_scholar
from scholar_agent.verification.matching import normalize_title


def paper_key(p: Paper) -> str:
    """Same DOI = same paper; otherwise fall back to the normalised title."""
    return f"doi:{p.doi}" if p.doi else f"t:{normalize_title(p.title)}"


def merge(a: Paper, b: Paper) -> Paper:
    """Fill gaps in `a` with values from `b`. OpenAlex fields win when both exist."""
    data = a.model_dump()
    for k, v in b.model_dump().items():
        if data.get(k) in (None, "", []) and v not in (None, "", []):
            data[k] = v
    return Paper(**data)


def rrf_fuse(ranked_lists: list[list[Paper]], k: int = 60) -> list[Paper]:
    """Reciprocal Rank Fusion: a paper ranked high by several queries/sources rises to the top."""
    scores: dict[str, float] = {}
    papers: dict[str, Paper] = {}
    for lst in ranked_lists:
        for rank, p in enumerate(lst):
            key = paper_key(p)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank + 1)
            papers[key] = merge(papers[key], p) if key in papers else p
    out = []
    for key, s in sorted(scores.items(), key=lambda x: -x[1]):
        p = papers[key]
        p.score = round(s, 5)
        out.append(p)
    return out


def multi_search(queries: list[str], per_query: int = 20, from_year: int | None = None,
                 use_s2: bool = True) -> list[Paper]:
    lists: list[list[Paper]] = []
    for q in queries:
        lists.append(openalex.search(q, per_page=per_query, from_year=from_year))
        if use_s2:
            try:
                lists.append(semantic_scholar.search(q, limit=per_query))
            except Exception:  # S2 is a bonus source; never let it break a run
                pass
    fused = rrf_fuse(lists)
    return [p for p in fused if not p.is_retracted]