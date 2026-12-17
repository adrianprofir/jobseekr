"""Safe Markdown for saved job ads: capture, paste, render."""

from __future__ import annotations

import html
import re
from urllib.parse import urlparse

import markdown as markdown_lib
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

MAX_MARKDOWN_CHARS = 50_000

ALLOWED_TAGS = {
    "a",
    "blockquote",
    "br",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "ol",
    "p",
    "strong",
    "ul",
}
ALLOWED_ATTRS = {"a": {"href", "title"}}
SAFE_LINK_SCHEMES = ("http", "https", "mailto")


def plain_from_markdown(source: str, *, limit: int | None = 50_000) -> str:
    if not source:
        return ""
    text = source
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"^[-*+]\s+", "", text, flags=re.M)
    text = " ".join(text.split())
    if limit is not None and len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def normalize_markdown(source: str) -> str:
    if not isinstance(source, str):
        return ""
    return source.replace("\r\n", "\n").replace("\r", "\n").strip()


def trim_markdown(source: str) -> str:
    """Cap length for newly captured or pasted HTML conversion only."""
    source = normalize_markdown(source)
    if len(source) > MAX_MARKDOWN_CHARS:
        source = source[:MAX_MARKDOWN_CHARS].rstrip() + "\n\n…"
    return source


_MARKDOWN_METACHAR_RE = re.compile(r"([\\`*_{}\[\]()#+\-.!|])")


def legacy_plain_to_markdown(plain: str) -> str:
    """Turn a pre-format plain-text copy into Markdown that displays literally."""
    if not plain:
        return ""
    lines = []
    for line in plain.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        escaped = html.escape(line, quote=False)
        escaped = _MARKDOWN_METACHAR_RE.sub(r"\\\1", escaped)
        lines.append(escaped)
    return "\n".join(lines)


def html_fragment_to_markdown(markup: str) -> str:
    if not isinstance(markup, str):
        return ""
    if "<" not in markup and "&lt;" in markup:
        markup = html.unescape(markup)
    return html_to_markdown(BeautifulSoup(markup, "html.parser"))


def _inline_html(node) -> str:
    if isinstance(node, NavigableString):
        if type(node) is NavigableString:
            return html.unescape(str(node))
        return ""
    if not isinstance(node, Tag):
        return ""
    name = node.name
    if name in {"script", "style", "noscript", "svg", "template"}:
        return ""
    if name == "br":
        return "\n"
    if name in {"div", "span"}:
        return _inline_walk(node)
    inner = _inline_walk(node)
    if name in {"strong", "b"}:
        return f"**{inner}**" if inner else ""
    if name in {"em", "i"}:
        return f"*{inner}*" if inner else ""
    if name == "a":
        href = (node.get("href") or "").strip()
        if href and _safe_href(href):
            return f"[{inner or href}]({href})"
        return inner
    return inner


def _inline_walk(root) -> str:
    if isinstance(root, NavigableString):
        if type(root) is NavigableString:
            return html.unescape(str(root))
        return ""
    if not isinstance(root, Tag):
        return ""

    parts: list[str] = []
    stack = list(reversed(list(root.children)))
    while stack:
        node = stack.pop()
        if isinstance(node, Comment):
            continue
        if isinstance(node, NavigableString):
            if type(node) is NavigableString:
                parts.append(html.unescape(str(node)))
            continue
        if not isinstance(node, Tag):
            continue
        if node.name in {"script", "style", "noscript", "svg", "template"}:
            continue
        if node.name == "br":
            parts.append("\n")
            continue
        if node.name in {"div", "span"}:
            stack.extend(reversed(list(node.children)))
            continue
        if node.name in {"strong", "b", "em", "i", "a"}:
            parts.append(_inline_html(node))
            continue
        stack.extend(reversed(list(node.children)))
    return "".join(parts)


BLOCK_CONTAINER_TAGS = {
    "p",
    "div",
    "section",
    "article",
    "blockquote",
    "main",
    "body",
    "[document]",
}
LIST_TAGS = {"ul", "ol"}
# Markdown nests a list under its item with four spaces (Python-Markdown needs four).
LIST_INDENT = "    "
# Hostile pages can nest elements deeply; past this depth the rest is read as inline text.
MAX_BLOCK_DEPTH = 40


def _list_markdown(node, depth: int) -> str:
    lines: list[str] = []
    number = 0
    for child in node.children:
        if not isinstance(child, Tag):
            continue
        if child.name != "li":
            block = _block_html(child, depth + 1)
            if block:
                lines.append(block)
            continue
        number += 1
        marker = f"{number}." if node.name == "ol" else "-"
        inline: list[str] = []
        nested: list[str] = []
        for part in child.children:
            if isinstance(part, Tag) and part.name in LIST_TAGS:
                nested.append(_list_markdown(part, depth + 1))
            else:
                inline.append(_inline_html(part))
        text = "".join(inline).strip()
        if text or nested:
            lines.append(f"{marker} {text}".rstrip())
        for sub in nested:
            lines.extend(f"{LIST_INDENT}{line}" for line in sub.split("\n") if line)
    return "\n".join(lines)


def _block_html(node, depth: int = 0) -> str:
    if isinstance(node, NavigableString):
        text = _inline_html(node).strip()
        return text
    if not isinstance(node, Tag):
        return ""
    name = node.name
    if name in {"script", "style", "noscript", "svg", "template"}:
        return ""
    if depth > MAX_BLOCK_DEPTH:
        return _inline_html(node).strip()
    if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        level = int(name[1])
        text = _inline_html(node).strip()
        return f"{'#' * level} {text}" if text else ""
    if name == "li":
        text = _inline_html(node).strip()
        return f"- {text}" if text else ""
    if name in LIST_TAGS:
        return _list_markdown(node, depth)
    if name in BLOCK_CONTAINER_TAGS:
        # Consecutive inline children (text, bold, links) are one paragraph; only
        # block children (lists, headings, nested paragraphs) start a new chunk.
        chunks: list[str] = []
        run: list[str] = []

        def flush_run():
            text = "".join(run).strip()
            if text:
                chunks.append(text)
            run.clear()

        for child in node.children:
            if isinstance(child, Tag) and (
                child.name in BLOCK_CONTAINER_TAGS
                or child.name in LIST_TAGS
                or child.name in {"h1", "h2", "h3", "h4", "h5", "h6"}
            ):
                flush_run()
                block = _block_html(child, depth + 1)
                if block:
                    chunks.append(block)
            else:
                run.append(_inline_html(child))
        flush_run()
        return "\n\n".join(chunks)
    return _inline_html(node)


def html_to_markdown(node) -> str:
    """Readable Markdown from an HTML element."""
    text = _block_html(node).replace("\xa0", " ")
    text = re.sub(r"\n{3,}", "\n\n", text)
    lines = []
    for line in text.split("\n"):
        indent = re.match(r"(?: {4})+(?=(?:-|\d+\.) )", line)
        line = " ".join(line.split())
        if indent and line:
            line = indent.group(0) + line
        if line or (lines and lines[-1]):
            lines.append(line)
    return trim_markdown("\n".join(lines).strip())


def paste_html_to_markdown(markup: str) -> str:
    soup = BeautifulSoup(markup or "", "html.parser")
    for tag in soup.find_all(["b", "i"]):
        tag.name = "strong" if tag.name == "b" else "em"
    for tag in soup.find_all(True):
        if tag.name not in ALLOWED_TAGS:
            tag.unwrap()
        else:
            allowed = ALLOWED_ATTRS.get(tag.name, set())
            for attr in list(tag.attrs):
                if attr not in allowed:
                    del tag[attr]
            if tag.name == "a":
                href = (tag.get("href") or "").strip()
                if not href or not _safe_href(href):
                    tag.unwrap()
    container = soup.body if soup.body else soup
    return html_to_markdown(container)


def _safe_href(href: str) -> bool:
    try:
        parsed = urlparse(href.strip())
    except ValueError:
        return False
    if parsed.scheme:
        return parsed.scheme.lower() in SAFE_LINK_SCHEMES
    return href.startswith("/") or href.startswith("#")


def sanitize_rendered_html(fragment: str) -> str:
    soup = BeautifulSoup(fragment or "", "html.parser")
    for tag in soup.find_all(True):
        if tag.name not in ALLOWED_TAGS:
            tag.unwrap()
            continue
        allowed = ALLOWED_ATTRS.get(tag.name, set())
        for attr in list(tag.attrs):
            if attr not in allowed:
                del tag[attr]
        if tag.name == "a":
            href = (tag.get("href") or "").strip()
            if not href or not _safe_href(href):
                tag.unwrap()
    return soup.decode()


_renderer = markdown_lib.Markdown(
    extensions=["sane_lists", "markdown.extensions.nl2br"],
    output_format="html5",
)


def render_markdown(source: str) -> str:
    if not source:
        return ""
    rendered = _renderer.reset().convert(source)
    return sanitize_rendered_html(rendered)
