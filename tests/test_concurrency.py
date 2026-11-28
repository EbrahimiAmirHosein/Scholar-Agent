"""The agent runs tool calls in parallel threads. These tests guard the shared state."""

import threading

import httpx
import respx

from scholar_agent.http import Cache

BIB = """ @article{Qu_2021, title={Genetic mutation and biological pathway prediction}, volume={5},
 DOI={10.1038/s41698-021-00225-9}, journal={npj Precision Oncology}, author={Qu, Hui and Zhou, Mu},
 year={2021}, month=sept }"""


def test_cache_is_safe_under_parallel_tool_calls(tmp_path):
    c = Cache(tmp_path / "c.sqlite", 30)
    for i in range(200):
        c.set(f"k{i}", f"value-{i}")
    problems = []

    def worker(n):
        for j in range(300):
            i = (n * 31 + j) % 200
            try:
                if c.get(f"k{i}") != f"value-{i}":
                    problems.append("wrong value")
                c.set(f"x{n}-{j}", "y")
            except Exception as e:  # noqa: BLE001
                problems.append(repr(e))

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert problems == []


@respx.mock
def test_get_bibtex_saves_file_once_and_returns_key(tmp_path, monkeypatch):
    from scholar_agent.agent import tools
    from scholar_agent.config import get_settings
    monkeypatch.setenv("SCHOLAR_AGENT_BIB_PATH", str(tmp_path / "refs.bib"))
    get_settings.cache_clear()
    respx.get(url__startswith="https://api.openalex.org/works/doi:").mock(
        return_value=httpx.Response(200, json={"display_name": "Genetic mutation", "publication_year": 2021,
                                               "doi": "https://doi.org/10.1038/s41698-021-00225-9",
                                               "authorships": [{"author": {"display_name": "Hui Qu"}}]}))
    respx.get("https://doi.org/10.1038/s41698-021-00225-9").mock(return_value=httpx.Response(200, text=BIB))

    out1 = tools.get_bibtex.invoke({"doi": "10.1038/s41698-021-00225-9"})
    out2 = tools.get_bibtex.invoke({"doi": "10.1038/s41698-021-00225-9"})
    text = (tmp_path / "refs.bib").read_text()
    assert out1.startswith("@qu2021genetic") and "saved to" in out1
    assert "already in" in out2
    assert text.count("10.1038/s41698-021-00225-9") == 1   # saved once
    assert "@article{qu2021genetic," in text                # official text, our key


@respx.mock
def test_bibtex_for_a_different_doi_is_rejected(tmp_path, monkeypatch):
    from scholar_agent.agent import tools
    from scholar_agent.config import get_settings
    monkeypatch.setenv("SCHOLAR_AGENT_BIB_PATH", str(tmp_path / "refs.bib"))
    get_settings.cache_clear()
    respx.get(url__startswith="https://api.openalex.org/works/doi:").mock(return_value=httpx.Response(404))
    respx.get("https://doi.org/10.9999/other").mock(return_value=httpx.Response(200, text=BIB))
    out = tools.get_bibtex.invoke({"doi": "10.9999/other"})
    assert out.startswith("TOOL ERROR") and "not 10.9999/other" in out
    assert not (tmp_path / "refs.bib").exists()

def test_save_bibtex_matches_doi_exactly_and_renames_taken_key(tmp_path, monkeypatch):
    from scholar_agent.agent import tools
    from scholar_agent.config import get_settings
    monkeypatch.setenv("SCHOLAR_AGENT_BIB_PATH", str(tmp_path / "refs.bib"))
    get_settings.cache_clear()
    assert tools.save_bibtex("@article{qu2021deep, doi={10.1/abc}}", "10.1/abc")[1:] == ("qu2021deep", True)
    # 10.1/ab is a prefix of 10.1/abc but a different paper; same generated key
    assert tools.save_bibtex("@article{qu2021deep, doi={10.1/ab}}", "10.1/ab")[1:] == ("qu2021deepb", True)
    assert tools.save_bibtex("@article{qu2021deep, doi={10.1/ab}}", "10.1/AB")[1:] == ("qu2021deepb", False)
    assert "@article{qu2021deepb," in (tmp_path / "refs.bib").read_text()


def test_unique_key():
    from scholar_agent.bibtex_out import unique_key
    assert unique_key("k", set()) == "k"
    assert unique_key("k", {"k", "kb"}) == "kc"
