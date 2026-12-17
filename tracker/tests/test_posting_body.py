import pytest
from bs4 import BeautifulSoup

from tracker.posting_body import (
    html_fragment_to_markdown,
    html_to_markdown,
    legacy_plain_to_markdown,
    paste_html_to_markdown,
    plain_from_markdown,
    render_markdown,
)


def test_html_paste_becomes_markdown_with_lists_and_emphasis():
    html = (
        "<h2>Role</h2><p>Join us.</p><ul><li><strong>Python</strong></li>"
        "<li><a href='https://jobs.example/apply'>Apply</a></li></ul>"
    )
    markdown = paste_html_to_markdown(html)

    assert "## Role" in markdown
    assert "**Python**" in markdown
    assert "[Apply](https://jobs.example/apply)" in markdown
    assert "<script>" not in markdown


def test_inline_markup_keeps_reading_order():
    node = BeautifulSoup("<p>We need <strong>Python</strong> developers now.</p>", "html.parser")
    markdown = html_to_markdown(node)

    assert markdown == "We need **Python** developers now."


def test_multiple_paragraphs_stay_in_source_order():
    markdown = html_fragment_to_markdown("<p>First paragraph</p><p>Second paragraph</p>")

    assert markdown.index("First paragraph") < markdown.index("Second paragraph")


def test_malformed_href_does_not_abort_conversion():
    markdown = html_fragment_to_markdown('<p>Call <a href="http://[bad">us</a></p>')

    assert "Call" in markdown
    assert "us" in markdown
    assert "http://[bad" not in markdown


def test_legacy_plain_text_renders_without_markdown_or_html_surprises():
    stored = legacy_plain_to_markdown("C++ <engineer>\n* not a list")
    rendered = render_markdown(stored)

    assert "C++" in rendered
    assert "engineer" in rendered
    assert "&lt;engineer&gt;" in rendered
    assert "<strong>" not in rendered
    assert "<ul>" not in rendered
    assert "not a list" in rendered


def test_rendered_markdown_strips_unsafe_html():
    html = render_markdown("Hello <script>alert(1)</script> **bold**")
    assert "<script>" not in html
    assert "<strong>bold</strong>" in html


def test_plain_from_markdown_for_search():
    source = "## Heading\n\n- Item one\n\n[Link](https://jobs.example)"
    assert "Heading" in plain_from_markdown(source)
    assert "Item one" in plain_from_markdown(source)
    assert "Link" in plain_from_markdown(source)
    assert "https://" not in plain_from_markdown(source)


def test_plain_from_markdown_can_keep_full_length():
    source = "x" * 60_000
    assert len(plain_from_markdown(source, limit=None)) == 60_000


@pytest.mark.parametrize(
    "href",
    ["javascript:alert(1)", "data:text/html,evil"],
)
def test_paste_drops_unsafe_links(href):
    markdown = paste_html_to_markdown(f'<p><a href="{href}">Click</a></p>')
    assert href not in markdown


def test_pasted_inline_markup_stays_in_its_paragraph():
    markdown = paste_html_to_markdown("<p>We need a <strong>great</strong> engineer.</p>")

    assert markdown == "We need a **great** engineer."


def test_pasted_b_and_i_become_bold_and_italic():
    markdown = paste_html_to_markdown("<p>A <b>bold</b> and <i>italic</i> word</p>")

    assert markdown == "A **bold** and *italic* word"


def test_pasted_text_around_a_list_keeps_paragraphs_and_inline_runs():
    markdown = paste_html_to_markdown(
        "Intro with <strong>bold</strong> text<ul><li>One</li></ul>Closing <em>line</em>"
    )

    assert markdown == "Intro with **bold** text\n\n- One\n\nClosing *line*"


def test_ordered_list_keeps_its_numbers():
    markdown = paste_html_to_markdown("<ol><li>First</li><li>Second</li></ol>")

    assert markdown == "1. First\n2. Second"
    rendered = render_markdown(markdown)
    assert "<ol>" in rendered
    assert "<li>First</li>" in rendered


def test_nested_lists_keep_their_structure():
    markdown = paste_html_to_markdown(
        "<ul><li>Top<ul><li>Sub a</li><li>Sub b</li></ul></li><li>Next</li></ul>"
    )

    assert markdown == "- Top\n    - Sub a\n    - Sub b\n- Next"
    rendered = render_markdown(markdown)
    assert rendered.count("<ul>") == 2
    assert "<li>Sub a</li>" in rendered


def test_fragment_keeps_paragraphs_headings_and_lists():
    markdown = html_fragment_to_markdown(
        "<h2>Role</h2><p>First <b>para</b></p><p>Second</p><ol><li>x</li></ol>"
    )

    assert markdown == "## Role\n\nFirst **para**\n\nSecond\n\n1. x"


def test_nested_blocks_become_separate_paragraphs():
    markdown = paste_html_to_markdown("<div><p>One</p><div>Two <strong>bold</strong></div></div>")

    assert markdown == "One\n\nTwo **bold**"


def test_deeply_nested_markup_does_not_crash_conversion():
    markup = "<div>" * 3000 + "deep text" + "</div>" * 3000

    assert "deep text" in html_fragment_to_markdown(markup)
