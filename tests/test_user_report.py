"""Regression tests from a real user's 152-entry .bib (user test/, Nov 2026). Every HTTP call is
mocked; respx fails the test on any request that isn't, so 'skipped' entries prove no lookup ran."""

import httpx
import respx

from scholar_agent.models import Status
from scholar_agent.verification.matching import family_names, normalize_title
from scholar_agent.verification.verifier import verify_bib_file, verify_bib_text


def item(doi, title, authors, year, venue="J"):
    return {"DOI": doi, "title": [title], "container-title": [venue], "issued": {"date-parts": [[year]]},
            "author": [{"family": f, "given": g} for f, g in authors]}


def mock(search_items, bibtex: dict[str, str]):
    respx.get("https://api.crossref.org/works").mock(
        return_value=httpx.Response(200, json={"message": {"items": search_items}}))
    for doi, text in bibtex.items():
        respx.get(f"https://doi.org/{doi}").mock(return_value=httpx.Response(200, text=text))
    respx.get(url__startswith="https://api.openalex.org/works/doi:").mock(return_value=httpx.Response(404))
    respx.get("https://api.openalex.org/works").mock(return_value=httpx.Response(200, json={"results": []}))


def test_latex_accents_and_non_latin_titles_normalise_correctly():
    assert normalize_title(r"Doll{\'a}r") == normalize_title("Dollár") == "dollar"
    assert family_names(r"Mul{\'\i}{\v{c}}kov{\'a}, Eva") == family_names("Mulíčková, Eva") == {"mulickova"}
    assert normalize_title(r"M{\aa}rten") == normalize_title("Mårten")
    # Deleting Cyrillic made this equal to "fastapi" and matched @software{fastapi}
    assert normalize_title("РАЗРАБОТКА СИСТЕМЫ НА ОСНОВЕ FASTAPI") != "fastapi"


@respx.mock
def test_software_and_websites_are_skipped_and_placeholders_flagged():
    bib = """@software{fastapi, author={Ramírez, Sebastián}, title={FastAPI}, year={2026}}
@misc{geofabrik, title={Geofabrik downloads}, howpublished={\\url{https://download.geofabrik.de}},
  note={Accessed: YYYY-MM-DD; licensed under ODbL}}"""
    results, corrected = verify_bib_text(bib)
    assert [r.status for r in results] == [Status.SKIPPED, Status.SKIPPED]
    assert any("YYYY" in w for w in results[1].warnings)
    assert corrected == bib


@respx.mock
def test_same_title_with_no_shared_author_is_not_accepted():
    # brown2020language was replaced by a 2026 book chapter with the same title
    mock([item("10.65525/x", "Language Models are Few-Shot Learners", [("Malakar", "Sourav")], 2026)], {})
    [r], corrected = verify_bib_text("@article{brown2020, title={Language models are few-shot learners},"
                                     " author={Brown, Tom and Mann, Benjamin}, year={2020}}")
    assert r.status == Status.NOT_FOUND and "no author" in r.note
    assert "Malakar" not in corrected


# fischler1981random became the 1987 reprint; krizhevsky2012 became the 2017 CACM reprint
AUTHORS = [("Fischler", "Martin A."), ("Bolles", "Robert C.")]
TITLE = "Random sample consensus: a paradigm for model fitting"
REPRINT = item("10.1016/reprint", TITLE, AUTHORS, 1987, "Readings in Computer Vision")
ENTRY = "@article{fischler1981, title={" + TITLE + "}, author={Fischler, Martin A and Bolles, Robert C}, year={1981}}"


@respx.mock
def test_reprint_alone_is_not_accepted():
    mock([REPRINT], {})
    [r], corrected = verify_bib_text(ENTRY)
    assert r.status == Status.AMBIGUOUS and "reprint" in r.note and corrected == ENTRY


@respx.mock
def test_original_wins_over_reprint_with_same_title_and_authors():
    title, entry = TITLE, ENTRY
    original = item("10.1145/358669.358692", TITLE, AUTHORS, 1981, "Communications of the ACM")
    mock([REPRINT, original], {"10.1145/358669.358692":
         "@article{F, title={" + title + "}, author={Fischler, Martin A. and Bolles, Robert C.}, year={1981},"
         " DOI={10.1145/358669.358692}, journal={Communications of the ACM}}"})
    [r], _ = verify_bib_text(entry)
    assert r.matched.doi == "10.1145/358669.358692"


@respx.mock
def test_only_content_errors_are_changed_and_the_file_layout_is_kept(tmp_path):
    official = """@article{Rowell_2003, title={The world of touch: an international survey of tactile maps.
 Part 1: production}, volume={21}, number={3}, DOI={10.1177/026461960302100303},
 journal={British Journal of Visual Impairment}, publisher={SAGE Publications},
 author={Ungar, S. and Rowell, J.}, year={2004}, pages={98–104} }"""
    mock([item("10.1177/026461960302100303", "The world of touch: an international survey of tactile maps. "
               "Part 1: production", [("Rowell", "J."), ("Ungar", "S.")], 2003)],
         {"10.1177/026461960302100303": official})
    original = """% my comment
@string{bjvi = {British Journal of Visual Impairment}}

@article{rowell2003world,
  title={The world of touch: an international survey of tactile maps. Part 1: production},
  author={Rowell, Jonathan and Ungar, Simon},
  journal=bjvi,
  volume={21},
  number={3},
  pages={98--104},
  year={2003},
  publisher={Sage Publications, Sage CA: Thousand Oaks, CA}
}

@software{mapnik, title={Mapnik}, url={https://mapnik.org}}
"""
    bib = tmp_path / "refs.bib"
    bib.write_text(original)
    r = verify_bib_file(bib)[0]

    # Dashes, publisher name, initials, author order: not errors. Year 2003 vs 2004: warn only.
    assert [c.field for c in r.changes] == ["doi"]
    assert any("2004" in w for w in r.warnings)
    corrected = (tmp_path / "refs.corrected.bib").read_text()
    assert corrected == original.replace(
        "@article{rowell2003world,", "@article{rowell2003world,\n  doi = {10.1177/026461960302100303},")
    report = (tmp_path / "refs.report.md").read_text()
    assert "- **rowell2003world**: 10.1177/026461960302100303" in report and "2004" in report


@respx.mock
def test_early_access_pages_and_html_entities_are_not_written():
    official = ("@article{V, title={Multi-Task Learning for Dense Prediction Tasks: A Survey},"
                " author={Vandenhende, Simon}, year={2022}, pages={1–1}, DOI={10.1109/tpami.1},"
                " journal={Information Processing &amp; Management}}")
    mock([item("10.1109/tpami.1", "Multi-Task Learning for Dense Prediction Tasks: A Survey",
               [("Vandenhende", "Simon")], 2022)], {"10.1109/tpami.1": official})
    [r], corrected = verify_bib_text("@article{v, title={Multi-task learning for dense prediction tasks: a survey},"
                                     " author={Vandenhende, Simon}, year={2022}, pages={3614--3633}}")
    assert [c.field for c in r.changes] == ["doi", "journal"]
    assert "pages={3614--3633}" in corrected and "1–1" not in corrected
    assert "journal = {Information Processing \\& Management}," in corrected
