"""Regression tests from the 104-entry computational-pathology .bib (issue report, Nov 2026).
Every HTTP call is mocked; respx fails the test on any request that isn't."""

import json

import httpx
import respx

from scholar_agent.models import Paper, Status
from scholar_agent.verification.citations import check_citations
from scholar_agent.verification.matching import match_score, normalize_title
from scholar_agent.verification.verifier import _tex, render_report, summarize, verify_bib_text

OFFICIAL = "@article{X, DOI={%s}, year={%s}}"


def item(doi, title, authors, year, venue="J", kind="journal-article", page=None, volume=None, subtitle=None):
    it = {"DOI": doi, "title": [title], "container-title": [venue], "issued": {"date-parts": [[year]]},
          "type": kind, "author": [{"family": f, "given": g} for f, g in authors]}
    it.update({k: v for k, v in (("page", page), ("volume", volume), ("subtitle", subtitle and [subtitle])) if v})
    return it


def mock(crossref_items, bibtex=None, openalex=None):
    respx.get("https://api.crossref.org/works").mock(
        return_value=httpx.Response(200, json={"message": {"items": crossref_items}}))
    respx.get("https://api.openalex.org/works").mock(
        return_value=httpx.Response(200, json={"results": openalex or []}))
    respx.get(url__startswith="https://api.openalex.org/works/doi:").mock(return_value=httpx.Response(404))
    for doi, text in (bibtex or {}).items():
        respx.get(f"https://doi.org/{doi}").mock(return_value=httpx.Response(200, text=text))


def one(bib):
    [r], corrected = verify_bib_text(bib)
    return r, corrected


# --- 1. no wrong edits -------------------------------------------------------------------------

def test_one_word_title_is_not_contained_match():  # radford2021clip -> chapter titled "Learning"
    cand = Paper(title="Learning", authors=["Radford, A"], year=2021, source="t")
    assert match_score("Learning transferable visual models from natural language supervision",
                       "Radford, A", "2021", cand) < 80


@respx.mock
def test_book_is_not_matched_to_a_review_of_it():  # bishop2006prml
    mock([item("10.1117/1.2819119", "Book Review: Pattern Recognition and Machine Learning",
               [("Nasrabadi", "Nasser M.")], 2007, "Journal of Electronic Imaging")])
    bib = ("@book{bishop2006, title={Pattern recognition and machine learning},"
           " author={Bishop, Christopher M and Nasrabadi, Nasser M}, year={2006}, publisher={Springer}}")
    r, corrected = one(bib)
    assert r.status == Status.AMBIGUOUS and "review" in r.note and corrected == bib


@respx.mock
def test_different_title_and_other_authors_is_another_work():  # mcinnes2018umap -> JOSS paper
    mock([item("10.21105/joss.00861", "UMAP: Uniform Manifold Approximation and Projection",
               [("McInnes", "Leland"), ("Healy", "John"), ("Saul", "Nathaniel"), ("Großberger", "Lukas")], 2018,
               "Journal of Open Source Software")])
    bib = ("@article{umap, title={Umap: Uniform manifold approximation and projection for dimension reduction},"
           " author={McInnes, Leland and Healy, John and Melville, James}, year={2018}}")
    r, corrected = one(bib)
    assert r.status == Status.AMBIGUOUS and "different work" in r.note and corrected == bib


@respx.mock
def test_crossref_subtitle_is_used_and_the_other_venue_loses():  # ribeiro2016lime: KDD, not NAACL
    authors = [("Ribeiro", "Marco Tulio"), ("Singh", "Sameer"), ("Guestrin", "Carlos")]
    naacl = item("10.18653/v1/n16-3020", "“Why Should I Trust You?”: Explaining the Predictions of Any Classifier",
                 authors, 2016, "Proceedings of the 2016 Conference of the North American Chapter of the ACL",
                 "proceedings-article", page="97-101")
    kdd = item("10.1145/2939672.2939778", '"Why Should I Trust You?"', authors, 2016,
               "Proceedings of the 22nd ACM SIGKDD International Conference on Knowledge Discovery and Data Mining",
               "proceedings-article", page="1135-1144", subtitle="Explaining the Predictions of Any Classifier")
    mock([naacl, kdd], {"10.1145/2939672.2939778": OFFICIAL % ("10.1145/2939672.2939778", 2016)})
    r, _ = one('@inproceedings{lime, title={" Why should i trust you?" Explaining the predictions of any classifier},'
               " author={Ribeiro, Marco Tulio and Singh, Sameer and Guestrin, Carlos}, year={2016}, pages={1135--1144},"
               " booktitle={Proceedings of the 22nd ACM SIGKDD international conference on knowledge discovery and"
               " data mining}}")
    assert [(c.field, c.new) for c in r.changes] == [("doi", "10.1145/2939672.2939778")]


def test_publisher_html_becomes_latex_and_is_ignored_when_comparing():  # frascarelli2024tp53, gadermayr
    assert _tex("Prediction of <i>TP53</i> &amp; CO<sub>2</sub>") == r"Prediction of \textit{TP53} \& CO\textsubscript{2}"
    assert normalize_title("MIL for H&amp;E\u00a0slides") == normalize_title("MIL for H&E slides")


@respx.mock
def test_authors_are_never_rewritten_only_reported():  # arrieta2020explainable, bowtell2015rethinking
    official = ("@article{A, title={Explainable AI}, author={Barredo Arrieta, Alejandro and Garcia, Salvador and"
                " Gil-Lopez, Sergio and Bast, Robert C.}, DOI={10.1/xai}, year={2020}}")
    mock([item("10.1/xai", "Explainable AI", [("Barredo Arrieta", "Alejandro"), ("Garcia", "Salvador"),
                                              ("Gil-Lopez", "Sergio"), ("Bast", "Robert C.")], 2020)],
         {"10.1/xai": official})
    bib = (r"@article{x, title={Explainable AI}, author={Arrieta, Alejandro Barredo and Garc{\'\i}a, Salvador"
           r" and Gil-L{\'o}pez, Sergio and Bast Jr, Robert C}, year={2020}}")
    r, corrected = one(bib)
    assert r.status == Status.DOI_ADDED and r.warnings == []  # Arrieta = Barredo Arrieta, Bast Jr = Bast
    assert r"Garc{\'\i}a" in corrected and "Bast Jr" in corrected


# --- 2. papers Crossref doesn't have -----------------------------------------------------------

ARXIV_XML = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><entry>
<id>http://arxiv.org/abs/1802.03426v3</id><published>2018-02-09T00:00:00Z</published>
<title>UMAP: Uniform Manifold Approximation and Projection for Dimension Reduction</title>
<author><name>Leland McInnes</name></author><author><name>John Healy</name></author>
<author><name>James Melville</name></author>%s</entry></feed>"""


@respx.mock
def test_arxiv_id_is_looked_up_directly():
    respx.get("http://export.arxiv.org/api/query").mock(return_value=httpx.Response(200, text=ARXIV_XML % ""))
    r, corrected = one("@article{umap, title={Umap: Uniform manifold approximation and projection for dimension"
                       " reduction}, author={McInnes, Leland}, journal={arXiv preprint arXiv:1802.03426}, year={2018}}")
    assert r.status == Status.DOI_ADDED and "doi = {10.48550/arxiv.1802.03426}" in corrected
    assert any("truncated" in w for w in r.warnings)  # 1 of 3 authors


@respx.mock
def test_arxiv_doi_not_put_on_a_venue_citation_but_published_version_reported():
    respx.get("http://export.arxiv.org/api/query").mock(return_value=httpx.Response(
        200, text=ARXIV_XML % "<arxiv:doi>10.21105/joss.00861</arxiv:doi>"))
    r, corrected = one("@inproceedings{umap, title={UMAP: Uniform Manifold Approximation and Projection for"
                       " Dimension Reduction}, author={McInnes, Leland and Healy, John and Melville, James},"
                       " booktitle={Some Conference}, eprint={1802.03426}, archivePrefix={arXiv}, year={2018}}")
    assert r.status == Status.VERIFIED and "doi =" not in corrected
    assert any("10.21105/joss.00861" in w for w in r.warnings)


@respx.mock
def test_openalex_finds_what_crossref_lacks_without_adding_the_preprint_doi():  # ilse2018, vaswani2017
    work = {"id": "https://openalex.org/W1", "display_name": "Attention-based Deep Multiple Instance Learning",
            "publication_year": 2018, "doi": "https://doi.org/10.48550/arxiv.1802.04712", "type": "preprint",
            "authorships": [{"author": {"display_name": n}} for n in ("Maximilian Ilse", "Jakub Tomczak", "Max Welling")]}
    mock([], openalex=[work])
    bib = ("@inproceedings{ilse2018, title={Attention-based deep multiple instance learning}, author={Ilse,"
           " Maximilian and Tomczak, Jakub and Welling, Max}, booktitle={International conference on machine"
           " learning}, year={2018}}")
    r, corrected = one(bib)
    assert r.status == Status.VERIFIED and "preprint" in r.note and corrected == bib


@respx.mock
def test_unresolvable_doi_is_never_added():  # raykar2010learning: ACM's 10.5555 placeholder
    work = {"display_name": "Learning From Crowds", "publication_year": 2010, "type": "article",
            "doi": "https://doi.org/10.5555/1756006.1859894", "authorships": [{"author": {"display_name": "Vikas Raykar"}}]}
    mock([], openalex=[work])
    respx.get("https://doi.org/10.5555/1756006.1859894").mock(return_value=httpx.Response(404))
    r, corrected = one("@article{raykar2010, title={Learning from crowds}, author={Raykar, Vikas C},"
                       " journal={Journal of machine learning research}, year={2010}}")
    assert r.status == Status.VERIFIED and r.changes == []


# --- 3. no false ambiguous ---------------------------------------------------------------------

@respx.mock
def test_published_version_beats_its_preprint():  # coudray2018, lehtonen2025histolytics
    a = [("Coudray", "Nicolas")]
    preprint = item("10.1101/197574", "Classification and mutation prediction from lung cancer slides", a, 2018,
                    "bioRxiv", "posted-content")
    paper = item("10.1038/s41591-018-0177-5", "Classification and mutation prediction from lung cancer slides", a,
                 2018, "Nature Medicine")
    mock([preprint, paper], {"10.1038/s41591-018-0177-5": OFFICIAL % ("10.1038/s41591-018-0177-5", 2018)})
    r, _ = one("@article{c, title={Classification and mutation prediction from lung cancer slides},"
               " author={Coudray, Nicolas}, journal={Nature medicine}, year={2018}}")
    assert r.status == Status.DOI_ADDED and r.changes[0].new == "10.1038/s41591-018-0177-5"


@respx.mock
def test_identical_title_twins_are_split_by_first_page():  # donehower2019: article vs correction
    a, t = [("Donehower", "Lawrence A.")], "Integrated Analysis of TP53 Gene and Pathway Alterations"
    mock([item("10.1016/j.celrep.2019.08.061", t, a, 2019, "Cell Reports", page="3010", volume="28"),
          item("10.1016/j.celrep.2019.07.001", t, a, 2019, "Cell Reports", page="1370-1384.e5", volume="28")],
         {"10.1016/j.celrep.2019.07.001": OFFICIAL % ("10.1016/j.celrep.2019.07.001", 2019)})
    r, _ = one("@article{d, title={Integrated analysis of TP53 gene and pathway alterations},"
               " author={Donehower, Lawrence A}, journal={Cell reports}, volume={28}, pages={1370--1384}, year={2019}}")
    assert r.changes[0].new == "10.1016/j.celrep.2019.07.001"


@respx.mock
def test_unrelated_closest_record_is_reported_as_not_found():  # adebayo2018sanity
    mock([item("10.1/more", "More Sanity Checks for Saliency Maps", [("Other", "A.")], 2020)])
    r, _ = one("@inproceedings{a, title={Sanity checks for saliency maps}, author={Adebayo, Julius}, year={2018}}")
    assert r.status == Status.NOT_FOUND and r.note.startswith("No record of this work found")
    assert r.candidates[0].score > 0  # per-candidate scores are filled in


@respx.mock
def test_junk_later_duplicate_is_not_called_a_reprint():  # shao2021transmil -> 10.65215/...
    mock([item("10.65215/x", "TransMIL: Transformer based correlated multiple instance learning",
               [("Shao", "Zhuchen")], 2025, venue=None)])
    r, _ = one("@inproceedings{s, title={TransMIL: Transformer based correlated multiple instance learning},"
               " author={Shao, Zhuchen}, year={2021}}")
    assert r.status == Status.NOT_FOUND and "reprint" not in r.note


@respx.mock
def test_failed_lookup_is_an_error_not_a_crash():
    respx.get("https://api.crossref.org/works").mock(return_value=httpx.Response(500))
    results, _ = verify_bib_text("@article{a, title={Anything at all here}, author={Doe, J}, year={2020}}\n"
                                 "@software{b, title={Tool}}")
    assert [r.status for r in results] == [Status.ERROR, Status.SKIPPED]


# --- 4. errors found without any lookup --------------------------------------------------------

@respx.mock
def test_key_that_does_not_fit_its_entry_is_flagged():  # wang2023self holds Chen 2022
    mock([])
    results, _ = verify_bib_text(
        "@article{wang2023self, title={Self-supervised vision transformers}, author={Chen, Richard J}, year={2022}}\n"
        "@article{camel2023enhancing, title={CAMEL2: Enhancing MIL}, author={Xu, Gang}, year={2023}}\n"
        "@article{heydari2024end, title={End to end}, author={Dastjerdi, Mohammad Mahdi Heydari}, year={2024}}\n"
        "@article{li2026survey, title={A survey: D. Li et al.}, author={Li, Dong}, year={2026}}")
    w = {r.key: r.warnings for r in results}
    assert any("names 'wang'" in x for x in w["wang2023self"])
    assert w["camel2023enhancing"] == [] and w["heydari2024end"] == []
    assert any("citation-manager" in x for x in w["li2026survey"])


def test_tex_cross_check(tmp_path):
    (tmp_path / "main.tex").write_text("See \\citep[p.~3]{a, b} and \\textcite{Ccase}.\n% \\cite{commented}\n")
    (tmp_path / "sup").mkdir()
    (tmp_path / "sup" / "s.tex").write_text("\\cite{missingkey}")
    r = check_citations(["a", "b", "ccase", "unused"], tmp_path)
    assert set(r["missing"]) == {"Ccase", "missingkey"} and r["missing_case_only"] == {"Ccase": "ccase"}
    assert r["unused"] == ["ccase", "unused"] and "commented" not in r["missing"]
    assert check_citations(["a"], tmp_path / "main.tex")["unused"] == []


# --- 5. reporting ------------------------------------------------------------------------------

@respx.mock
def test_summary_is_compact_and_report_lists_candidates():
    mock([item("10.1/t1", "Same title here", [("Doe", "J")], 2020, "A", page="1"),
          item("10.1/t2", "Same title here", [("Doe", "J")], 2020, "B", page="2")])
    results, _ = verify_bib_text("@article{k, title={Same title here}, author={Doe, J}, year={2020}}")
    assert results[0].status == Status.AMBIGUOUS
    s = summarize(results)
    assert s["needs_attention"][0]["candidates"] and len(json.dumps(s)) < 2000
    assert "- candidate: Same title here" in render_report(results)
