from multiwfn_wrapper.citations import REQUIRED, CitationCollector


def collect(text):
    collector = CitationCollector()
    for start in range(0, len(text), 7):  # output arrives in arbitrary pieces
        collector.feed(text[start : start + 7])
    return collector.found


def test_required_papers_are_always_listed():
    text = CitationCollector().as_text()
    assert all(reference in text for reference in REQUIRED)


def test_banner_adds_nothing():
    assert (
        collect(
            " Below paper ***MUST BE CITED*** if Multiwfn is utilized in your work:\n"
            "     Tian Lu, Feiwu Chen, J. Comput. Chem., 33, 580-592 (2012)\n"
            ' See "How to cite Multiwfn.pdf" for more information\n'
            " Multiwfn official website: http://example.org\n"
        )
        == []
    )


def test_references_in_their_different_forms():
    assert collect(
        " NOTE: please NOT ONLY cite the original paper (J. Comput. Chem., 33, 580-592 (2012)), "
        "BUT ALSO cite the paper describing the algorithm:\n"
        " A. Author, A journal without numbers\n"
        "\n"
        " Citation: Some Acta (Berl), 44, 129-138 (1977)\n"
        " Citation of an index: Carbon, 171, 514 (2021) DOI: 10.1000/x\n"
        " Citation of the method used\n"
        " GCDA: B. Author, A Method, J. Test, 4, 111-124 (2015)\n"
    ) == [
        "A. Author, A journal without numbers",
        "Citation: Some Acta (Berl), 44, 129-138 (1977)",
        "Citation of an index: Carbon, 171, 514 (2021) DOI: 10.1000/x",
        "GCDA: B. Author, A Method, J. Test, 4, 111-124 (2015)",
    ]


def test_menus_and_results_are_not_references():
    assert (
        collect(
            " 3 Method (J. Test, 9, 2226 (2013))\n 4 Other\n Volume: 12.3 (100 %)\n"
        )
        == []
    )


def test_paper_named_in_the_chosen_option():
    collector = CitationCollector()
    assert collector.add_option("Some analysis (JCC, 43, 539)")
    assert not collector.add_option("Paths connecting (3,-3) and (3,-1) CPs")
    assert not collector.add_option("Set grid (1,2,3)")
    assert len(collector.found) == 1
