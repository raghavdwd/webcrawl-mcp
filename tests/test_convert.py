from webcrawl_mcp.convert import convert
from webcrawl_mcp.losscheck import prose_coverage, structure_coverage

URL = "https://a.com/page"


def prose(topic):
    return "<p>" + f"This sentence explains {topic} in ordinary words for the reader. " * 6 + "</p>"


def page(body):
    return f"<html><head><title>T</title></head><body>{body}</body></html>"


def test_coverage_sees_loss_outside_the_extracted_part():
    html = page("".join(f"<section><h2>Part {i}</h2>{prose(f'topic {i}')}</section>" for i in range(20)))
    only_first = "## Part 0\n\n" + "This sentence explains topic 0 in ordinary words for the reader. " * 6
    assert prose_coverage(html, only_first) < 0.1
    assert structure_coverage(html, only_first) < 0.1


def test_poor_extraction_falls_back_to_the_whole_page(monkeypatch):
    html = page("<main>" + "".join(f"<h2>Part {i}</h2>{prose(f'topic {i}')}" for i in range(20)) + "</main>")
    monkeypatch.setattr("webcrawl_mcp.convert.to_markdown", lambda *_: ("## Part 0\n", []))
    markdown, missing, kept = convert(html, URL)
    assert kept == 1 and not missing
    assert all(f"## Part {i}\n" in markdown and f"topic {i} " in markdown for i in range(20))


def test_highlighted_code_keeps_its_lines():
    lines = "".join(f'<span class="line"><span>row</span> {i}</span>' for i in range(3))
    markdown, _, _ = convert(page(f"<article><h1>A</h1>{prose('x')}<pre><code>{lines}</code></pre>{prose('y')}</article>"), URL)
    assert "row 0\nrow 1\nrow 2" in markdown and "```" in markdown


def test_self_linked_headings_survive():
    parts = "".join(f'<h2 id="p{i}"><a href="#p{i}">Part {i}</a></h2>{prose(f"topic {i}")}' for i in range(4))
    markdown, _, _ = convert(page(f"<article>{parts}</article>"), URL)
    assert all(f"## Part {i}\n" in markdown for i in range(4))


def test_button_links_keep_their_address():
    link = '<p>Source: <a href="https://b.org/doc"><span>Read the reference</span><svg><path d="M0"/></svg></a></p>'
    markdown, _, _ = convert(page(f"<article><h1>A</h1>{prose('x')}{link}{prose('y')}</article>"), URL)
    assert "[Read the reference](https://b.org/doc)" in markdown


def test_hidden_wikipedia_equations_are_kept():
    math = """<span class="mwe-math-mathml-a11y" style="display: none;"><math class="mwe-math-element"
        data-mw='{"body":{"extsrc":"m \\\\ge d + 1"}}'><mi>m</mi></math></span>"""
    html = page(f"<article><h1>A</h1>{prose('x')}<p>There must be {math} measurements for this to work.</p>{prose('y')}</article>")
    assert r"$m \ge d + 1$" in convert(html, URL)[0]


def test_formula_in_a_div_stays_in_one_piece():
    formula = '<div class="eq">F = <span><span>G × m</span><span>/</span><span>r<sup>2</sup></span></span></div>'
    markdown, missing, _ = convert(page(f"<article><h1>A</h1>{prose('x')}{formula}{prose('y')}</article>"), URL)
    assert "F = G × m/r<sup>2</sup>" in markdown and not missing
