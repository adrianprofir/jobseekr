import pytest

from tracker.posting_body import (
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


@pytest.mark.parametrize(
    "href",
    ["javascript:alert(1)", "data:text/html,evil"],
)
def test_paste_drops_unsafe_links(href):
    markdown = paste_html_to_markdown(f'<p><a href="{href}">Click</a></p>')
    assert href not in markdown
