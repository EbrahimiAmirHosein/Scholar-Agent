from scholar_agent.models import Paper
from scholar_agent.verification.matching import family_names, match_score, normalize_title


def test_normalize_strips_latex_and_case():
    assert normalize_title(r"{Deep} Learning for \emph{DNA}") == "deep learning for dna"


def test_family_names_from_bibtex_string():
    assert family_names("LeCun, Yann and Bengio, Yoshua and others") == {"lecun", "bengio"}


def test_family_names_given_first():
    assert family_names("Geoffrey Hinton") == {"hinton"}


def test_exact_paper_scores_high():
    cand = Paper(title="Deep learning", authors=["LeCun, Yann", "Bengio, Yoshua"], year=2015, source="t")
    assert match_score("Deep Learning", "LeCun, Yann and Bengio, Yoshua", "2015", cand) >= 95


def test_different_paper_scores_low():
    cand = Paper(title="Attention is all you need", authors=["Vaswani, Ashish"], year=2017, source="t")
    assert match_score("Deep Learning", "LeCun, Yann", "2015", cand) < 60