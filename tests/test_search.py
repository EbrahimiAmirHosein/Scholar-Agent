from scholar_agent.discovery.search import rrf_fuse
from scholar_agent.models import Paper


def P(title, doi=None, src="openalex"):
    return Paper(title=title, doi=doi, source=src)


def test_rrf_dedupes_by_doi_and_rewards_agreement():
    a = [P("Paper A", "10.1/a"), P("Paper B", "10.1/b")]
    b = [P("Paper B (S2 copy)", "10.1/b", "semantic_scholar"), P("Paper C", "10.1/c")]
    fused = rrf_fuse([a, b])
    assert [p.doi for p in fused][0] == "10.1/b"   # found by both lists -> ranked first
    assert len(fused) == 3                          # duplicate merged


def test_rrf_dedupes_by_title_when_no_doi():
    fused = rrf_fuse([[P("Whole-Slide Images!")], [P("whole slide images")]])
    assert len(fused) == 1









def test_relevance_filter_drops_generic_references():
    from scholar_agent.discovery.search import filter_relevant
    queries = ["TP53 mutation prediction weakly supervised whole slide images"]
    papers = [
        P("Very Deep Convolutional Networks for Large-Scale Image Recognition"),
        P("Attention Is All You Need"),
        P("A Threshold Selection Method from Gray-Level Histograms"),
        P("Whole Slide Imaging-Based Prediction of TP53 Mutations Identifies an Aggressive Phenotype"),
        P("Predicting TP53 Biomarkers from Whole Slide Images across Human Solid Tumors"),
    ]
    kept = [p.title for p in filter_relevant(papers, queries)]
    assert kept == [papers[3].title, papers[4].title]


def test_snowball_respects_from_year(monkeypatch):
    from scholar_agent.discovery import citation_graph
    old = Paper(title="Otsu thresholding", year=1979, doi="10.1/old", openalex_id="W1", source="openalex")
    new = Paper(title="TP53 from WSI", year=2023, doi="10.1/new", openalex_id="W2", source="openalex")
    monkeypatch.setattr(citation_graph.openalex, "references_of", lambda oid, limit: [old])
    monkeypatch.setattr(citation_graph.openalex, "cited_by", lambda oid, limit: [new])
    seed = Paper(title="seed", openalex_id="W0", source="openalex")
    got = citation_graph.snowball([seed], from_year=2018)
    assert [p.year for p in got] == [2023]


def test_semantic_scholar_gets_year_filter():
    import httpx
    import respx
    from scholar_agent.providers import semantic_scholar
    with respx.mock:
        route = respx.get("https://api.semanticscholar.org/graph/v1/paper/search").mock(
            return_value=httpx.Response(200, json={"data": []}))
        semantic_scholar.search("tp53 wsi", from_year=2018)
        assert route.calls.last.request.url.params["year"] == "2018-"