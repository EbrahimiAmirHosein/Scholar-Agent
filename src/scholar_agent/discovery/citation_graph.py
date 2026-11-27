"""Snowballing: expand a set of seed papers through their references and citations."""

from scholar_agent.discovery.search import rrf_fuse
from scholar_agent.models import Paper
from scholar_agent.providers import openalex


def snowball(seeds: list[Paper], per_seed: int = 15, from_year: int | None = None) -> list[Paper]:
    """Backward (what the seeds cite) + forward (who cites the seeds), fused and deduplicated.
    Seeds' references are often old, generic papers (ImageNet, statistics), so the caller
    should also run filter_relevant() on the result."""
    lists = []
    seen = {s.openalex_id for s in seeds if s.openalex_id}
    for s in seeds:
        oid = s.openalex_id
        if not oid and s.doi:
            rec = openalex.get_by_doi(s.doi)
            oid = rec.openalex_id if rec else None
        if not oid:
            continue
        lists.append(openalex.references_of(oid, limit=per_seed))
        lists.append(openalex.cited_by(oid, limit=per_seed))
    return [p for p in rrf_fuse(lists)
            if p.openalex_id not in seen and not p.is_retracted
            and (from_year is None or (p.year or 0) >= from_year)]