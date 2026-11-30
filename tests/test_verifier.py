"""End-to-end verification with every HTTP call mocked (respx), so it runs offline."""

import httpx
import respx

from scholar_agent.models import Status
from scholar_agent.verification.verifier import verify_bib_file

CROSSREF_ITEM = {
    "DOI": "10.1038/nature14539",
    "title": ["Deep learning"],
    "author": [{"family": "LeCun", "given": "Yann"}, {"family": "Bengio", "given": "Yoshua"},
               {"family": "Hinton", "given": "Geoffrey"}],
    "container-title": ["Nature"],
    "issued": {"date-parts": [[2015, 5, 27]]},
    "volume": "521", "issue": "7553", "page": "436-444",
}

OFFICIAL_BIBTEX = """@article{LeCun_2015, title={Deep learning}, volume={521}, number={7553},
 ISSN={1476-4687}, DOI={10.1038/nature14539}, journal={Nature},
 author={LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, year={2015}, pages={436--444} }"""

BAD_BIB = """@article{lecun2015deep,
  title = {Deep Learning Methods},
  author = {LeCun, Yann and Bengio, Yoshua},
  year = {2016},
  note = {my own note}
}

@article{made_up_2023,
  title = {Quantum Tile Selection for Zebrafish Histology Transformers},
  author = {Nobody, A.},
  year = {2023}
}
"""


@respx.mock
def test_corrects_wrong_entry_and_flags_fake(tmp_path):
    unrelated = {"DOI": "10.1/x", "title": ["Something unrelated about fish"], "author": [{"family": "Other"}],
                 "issued": {"date-parts": [[2019]]}}

    def crossref_search(request):
        p = request.url.params
        # Mirrors real Crossref: the free-text search for the garbled title misses the Nature paper,
        # but the fielded title+author search ranks it first.
        if "query.title" in p and "Deep" in p["query.title"] and "lecun" in p["query.author"]:
            items = [CROSSREF_ITEM]
        else:
            items = [unrelated]
        return httpx.Response(200, json={"message": {"items": items}})

    respx.get("https://api.crossref.org/works").mock(side_effect=crossref_search)
    respx.get("https://api.openalex.org/works").mock(return_value=httpx.Response(200, json={"results": []}))
    respx.get("https://doi.org/10.1038/nature14539").mock(return_value=httpx.Response(200, text=OFFICIAL_BIBTEX))
    respx.get(url__startswith="https://api.openalex.org/works/doi:").mock(
        return_value=httpx.Response(200, json={"id": "https://openalex.org/W1", "display_name": "Deep learning",
                                               "is_retracted": False}))

    bib = tmp_path / "refs.bib"
    bib.write_text(BAD_BIB)
    results = {r.key: r for r in verify_bib_file(bib)}

    good = results["lecun2015deep"]
    assert good.status == Status.CORRECTED
    changed = {c.field for c in good.changes}
    assert changed == {"title", "journal", "doi", "volume", "number", "pages"}  # filled, author untouched
    assert any("says 2015" in w for w in good.warnings)  # 1 year off: warn only
    assert any("hinton" in w for w in good.warnings)     # authors are reported, never rewritten

    corrected = (tmp_path / "refs.corrected.bib").read_text()
    assert "@article{lecun2015deep," in corrected   # key preserved
    assert "Nature" in corrected
    assert "my own note" in corrected                # non-core field kept
    assert bib.read_text() == BAD_BIB                # original untouched

    assert results["made_up_2023"].status == Status.NOT_FOUND
    assert (tmp_path / "refs.report.md").exists()


@respx.mock
def test_doi_pointing_to_other_paper(tmp_path):
    respx.get(url__startswith="https://api.crossref.org/works/").mock(
        return_value=httpx.Response(200, json={"message": CROSSREF_ITEM}))
    bib = tmp_path / "x.bib"
    bib.write_text("@article{k, title={Attention is all you need}, doi={10.1038/nature14539}, year={2017}}")
    [r] = verify_bib_file(bib)
    assert r.status == Status.DOI_MISMATCH


def test_publisher_bibtex_with_bare_month_macro():
    """doi.org sometimes returns `month = sept`, which bibtexparser doesn't define."""
    from scholar_agent.verification.verifier import parse_bib_string
    e = parse_bib_string("@inproceedings{Xu_2014, title={Deep learning of feature representation},"
                         " year={2014}, month = sept, pages={1626--1630} }")
    assert e["month"] == "sept" and e["pages"] == "1626--1630"


def test_bib_file_with_undefined_macro_still_loads(tmp_path):
    from scholar_agent.verification.verifier import load_bib
    bib = tmp_path / "m.bib"
    bib.write_text("@article{k,\n  title = {T},\n  journal = jbc,\n  month = sept\n}\n")
    [e] = load_bib(bib).entries
    assert e["journal"] == "jbc" and e["month"] == "sept"

@respx.mock
def test_pasted_bibtex_is_verified_without_files(tmp_path):
    from scholar_agent.verification.verifier import verify_bib_text
    respx.get(url__startswith="https://api.crossref.org/works/").mock(
        return_value=httpx.Response(200, json={"message": CROSSREF_ITEM}))
    respx.get("https://doi.org/10.1038/nature14539").mock(return_value=httpx.Response(200, text=OFFICIAL_BIBTEX))
    respx.get(url__startswith="https://api.openalex.org/works/doi:").mock(
        return_value=httpx.Response(200, json={"display_name": "Deep learning", "is_retracted": False}))
    [r], corrected = verify_bib_text("@article{mykey, title={Deep learning}, doi={10.1038/nature14539}, year={2014}}")
    assert r.status == Status.CORRECTED and "@article{mykey," in corrected and "Hinton" in corrected


@respx.mock
def test_wrong_journal_makes_it_ambiguous_not_rewritten():
    """Same authors, close title, but the entry's journal contradicts the record (the LIME case)."""
    from scholar_agent.verification.verifier import verify_bib_text
    respx.get("https://api.crossref.org/works").mock(
        return_value=httpx.Response(200, json={"message": {"items": [CROSSREF_ITEM]}}))
    respx.get("https://api.openalex.org/works").mock(return_value=httpx.Response(200, json={"results": []}))
    entry = ("@article{k, title={Deep learning}, author={LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey},"
             " journal={IEEE Transactions on Neural Networks}, year={2015}}")
    [r], corrected = verify_bib_text(entry)
    assert r.status == Status.AMBIGUOUS and "Nature" in r.note and corrected == entry
