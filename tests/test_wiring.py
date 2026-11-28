import asyncio
import httpx
import respx


def test_agent_builds_with_all_tools():
    from scholar_agent.agent.graph import build_agent
    from scholar_agent.agent.tools import ALL_TOOLS
    agent = build_agent()
    assert agent is not None
    assert {t.name for t in ALL_TOOLS} == {
        "search_papers", "expand_citation_graph", "get_bibtex", "verify_reference", "verify_bibtex_file"}


def test_mcp_server_exposes_tools():
    from scholar_agent.mcp_server import mcp
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"search_papers", "get_bibtex", "verify_reference", "verify_bib_file", "verify_bibtex",
            "expand_citation_graph"} <= names


def test_search_tool_output_fits_small_context(monkeypatch):
    """25 papers with long abstracts must come back as a short tool result (< ~2.5k tokens)."""
    from scholar_agent.agent import tools
    from scholar_agent.models import Paper
    fake = [Paper(title=f"Paper {i} on whole-slide images", authors=[f"Author{j}, A." for j in range(10)],
                  year=2020, doi=f"10.1/{i}", abstract="word " * 500, source="openalex") for i in range(25)]
    monkeypatch.setattr(tools, "multi_search", lambda *a, **k: fake)
    out = tools.search_papers.invoke({"queries": ["x"]})
    assert out.count('"doi"') == tools.MAX_RESULTS
    assert len(out) < 10_000   # ~4 characters per token


def test_tool_failure_is_returned_not_raised(monkeypatch):
    """One broken API call must not crash the whole agent run."""
    from scholar_agent.agent import tools

    def boom(*a, **k):
        raise RuntimeError("401 Unauthorized")
    monkeypatch.setattr(tools, "multi_search", boom)
    out = tools.search_papers.invoke({"queries": ["x"]})
    assert out.startswith("TOOL ERROR in search_papers") and "401" in out

@respx.mock
def test_retry_after_http_date_does_not_crash(monkeypatch):
    from scholar_agent import http
    monkeypatch.setenv("SCHOLAR_MAX_RETRIES", "1")
    http.get_settings.cache_clear()
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    respx.get("https://x.test/").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
        httpx.Response(200, text="ok")])
    assert http.get_client().get_text("https://x.test/") == "ok"
