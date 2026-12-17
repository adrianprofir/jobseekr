"""Give Markdown documents CV structure before pandoc writes them to Word.

Pandoc knows headings, paragraphs and lists, but not "the contact line under the name"
or "the company line under a role". This module works on pandoc's JSON document tree and
marks those parts with the paragraph styles that the reference document defines, so the
look itself lives in one place: the styles of the Word file.

The conventions are described for users in
templates/tracker/includes/markdown_conventions.html and in the README.
"""

import re

TITLE = "Title"
HEADLINE = "Subtitle"
CONTACT = "Contact Details"
LIST_ITEM = "List Paragraph"
LETTER_TEXT = "Letter Text"
LETTER_OPENING = "Letter Opening"
LETTER_LIST_ITEM = "Letter List"
TABLE_HEADING = "Table Heading"
LEAD_IN = "Lead In"
HEADER_RULE = "Header Rule"
HORIZONTAL_RULE = "Horizontal Rule"

ROLE_LEVEL = 2
COMPANY_LEVEL = 3

# Longer lines are prose, not a headline, a contact line or a company line.
LABEL_MAX_CHARS = 160
# How many paragraphs under the name are searched for contact details.
HEADER_MAX_PARAGRAPHS = 4
# Lines of an address or a sign-off in a letter; they are kept as separate lines.
SHORT_LINE_MAX_CHARS = 60

BREAKS = ("SoftBreak", "LineBreak")
CONTACT_RE = re.compile(r"@|https?://|www\.|linkedin\.com|github\.com|\+\d", re.I)
SALUTATION_RE = re.compile(r"(dear|hi|hello|to whom|kære|hej|til rette)\b", re.I)


def structure_document(ast: dict, *, header_rule: bool = False) -> dict:
    """Return the pandoc tree with CV styles applied.

    ``header_rule`` adds the template's line between the name block and the first section.
    """
    blocks = _drop_redundant_rules([_clean(block) for block in ast["blocks"]])
    title_index = _title_index(blocks)
    before, title, rest = [], None, blocks
    if title_index is not None:
        before, title, rest = (
            blocks[:title_index],
            blocks[title_index],
            blocks[title_index + 1 :],
        )

    header: list[dict] = []
    letter = _is_letter(rest)
    if title:
        header, rest = _split_header(rest, letter=letter)
        header.insert(0, _styled(TITLE, _unwrap(title["c"][2])))
        if header_rule:
            header.append(_empty_paragraph("HeaderRule"))

    # "# Name, ## Section, ### Role" is the documented form. A document that also uses "#"
    # for its sections keeps its levels, so both end up with the same styles.
    shift = 0 if any(_level(block) == 1 for block in rest) else 1
    body = _style_body([*before, *rest], shift=shift, letter=letter)
    return {**ast, "blocks": header + body}


def plain_text(inlines: list[dict]) -> str:
    parts = []
    for inline in inlines:
        kind, content = inline["t"], inline.get("c")
        if kind == "Str":
            parts.append(content)
        elif kind == "Space":
            parts.append(" ")
        elif kind in BREAKS:
            parts.append("\n")
        elif kind in ("Code", "Math"):
            parts.append(content[1])
        elif kind in ("Link", "Image", "Span", "Quoted", "Cite"):
            parts.append(plain_text(content[1]))
        elif isinstance(content, list):
            parts.append(plain_text(content))
    return "".join(parts)


def _clean(node):
    """Turn <br>, which chat tools use inside tables, into a real line break."""
    if isinstance(node, list):
        return [_clean(item) for item in node]
    if isinstance(node, dict):
        if node.get("t") == "RawInline" and re.fullmatch(r"<br\s*/?>", node["c"][1].strip()):
            return {"t": "LineBreak"}
        return {key: _clean(value) for key, value in node.items()}
    return node


def _level(block: dict) -> int | None:
    return block["c"][0] if block["t"] == "Header" else None


def _drop_redundant_rules(blocks: list[dict]) -> list[dict]:
    """Drop "---" at the ends and next to headings, where the heading already separates."""
    kept = []
    for index, block in enumerate(blocks):
        if block["t"] == "HorizontalRule":
            following = next((b for b in blocks[index + 1 :] if b["t"] != "HorizontalRule"), None)
            if not kept or following is None or _level(following) or _level(kept[-1]):
                continue
            if kept[-1]["t"] == "HorizontalRule":
                continue
        kept.append(block)
    return kept


def _title_index(blocks: list[dict]) -> int | None:
    headings = [(index, _level(b)) for index, b in enumerate(blocks) if b["t"] == "Header"]
    if not headings or headings[0][1] != 1:
        return None
    first = headings[0][0]
    only_one = sum(level == 1 for _, level in headings) == 1
    return first if first == 0 or only_one else None


def _is_letter(blocks: list[dict]) -> bool:
    """A document without sections is running text, such as a cover letter."""
    if any(b["t"] == "Header" for b in blocks):
        return False
    bold_lines = [b for b in blocks[HEADER_MAX_PARAGRAPHS:] if _is_bold_label(b)]
    return len(bold_lines) <= 1


def _split_header(blocks: list[dict], *, letter: bool) -> tuple[list[dict], list[dict]]:
    """Split the headline and contact lines under the name from the rest."""
    candidates = []
    for block in blocks[:HEADER_MAX_PARAGRAPHS]:
        if block["t"] != "Para" or not all(_is_header_line(line) for line in _lines(block["c"])):
            break
        candidates.append(block)
    with_contact = [i for i, b in enumerate(candidates) if CONTACT_RE.search(plain_text(b["c"]))]
    if with_contact:
        size = with_contact[-1] + 1
    elif letter and not (candidates and _is_bold_label(candidates[0])):
        size = 0  # A letter that starts with a date or an address, not a headline.
    else:
        size = min(len(candidates), 1)

    header: list[dict] = []
    for line in [line for block in candidates[:size] for line in _lines(block["c"])]:
        is_headline = not header and not CONTACT_RE.search(plain_text(line))
        header.append(_styled(HEADLINE if is_headline else CONTACT, _unwrap(line)))
    rest = blocks[size:]
    while rest and rest[0]["t"] == "HorizontalRule":
        rest = rest[1:]
    return header, rest


def _is_header_line(inlines: list[dict]) -> bool:
    text = plain_text(inlines).strip()
    if not text or len(text) > LABEL_MAX_CHARS or SALUTATION_RE.match(text):
        return False
    return bool(CONTACT_RE.search(text)) or text[-1] not in ".,:;!?"


def _style_body(blocks: list[dict], *, shift: int, letter: bool) -> list[dict]:
    styled: list[dict] = []
    after_role = False
    for block in blocks:
        kind = block["t"]
        is_role = False
        if kind == "Header":
            level, attributes, inlines = block["c"]
            level = max(level - shift, 1)
            is_role = level == ROLE_LEVEL
            styled.append(_header(level, inlines, attributes))
        elif kind == "Para" and (_is_bold_label(block) or (after_role and _is_label(block))):
            styled.append(_header(COMPANY_LEVEL, _keep_lines(block["c"])))
        elif kind == "Para":
            inlines = _mark_lead_ins(block["c"])
            if letter:
                style = LETTER_TEXT if styled else LETTER_OPENING
                styled.append(_styled(style, _keep_short_lines(inlines)))
            else:
                styled.append({"t": "Para", "c": inlines})
        elif kind in ("BulletList", "OrderedList"):
            styled.append(_style_list(block, LETTER_LIST_ITEM if letter else LIST_ITEM))
        elif kind == "Table":
            styled.append(_style_table(block))
        elif kind == "HorizontalRule":
            styled.append(_empty_paragraph("HorizontalRule"))
        else:
            styled.append(block)
        after_role = is_role
    return styled


def _style_list(block: dict, style: str) -> dict:
    ordered = block["t"] == "OrderedList"
    items = block["c"][1] if ordered else block["c"]
    styled_items = []
    for item in items:
        styled = []
        for child in item:
            if child["t"] in ("Plain", "Para"):
                # Para, because pandoc forces its own "Compact" style on Plain.
                styled.append(_styled(style, child["c"]))
            elif child["t"] in ("BulletList", "OrderedList"):
                styled.append(_style_list(child, style))
            else:
                styled.append(child)
        styled_items.append(styled)
    return {**block, "c": [block["c"][0], styled_items] if ordered else styled_items}


def _style_table(block: dict) -> dict:
    attributes, caption, columns, (head_attributes, rows), *rest = block["c"]
    rows = [
        [
            row_attributes,
            [
                [*cell[:4], [_styled(TABLE_HEADING, b["c"]) for b in cell[4] if "c" in b]]
                for cell in cells
            ],
        ]
        for row_attributes, cells in rows
    ]
    return {**block, "c": [attributes, caption, columns, [head_attributes, rows], *rest]}


def _is_label(block: dict) -> bool:
    """A short line that is not a sentence, e.g. "Example Corp | 2020 - 2024"."""
    text = plain_text(block["c"]).strip()
    return 0 < len(text) <= LABEL_MAX_CHARS and text[-1] not in ".,:;!?"


def _is_bold_label(block: dict) -> bool:
    if block["t"] != "Para":
        return False
    visible = [i for i in block["c"] if i["t"] not in ("Space", *BREAKS)]
    return (
        bool(visible)
        and all(i["t"] == "Strong" for i in visible)
        and len(plain_text(block["c"])) <= LABEL_MAX_CHARS
    )


def _mark_lead_ins(inlines: list[dict]) -> list[dict]:
    """Style the bold label that opens a line, e.g. "**Languages:** Python, SQL"."""
    marked = []
    line_start = True
    for index, inline in enumerate(inlines):
        if line_start and inline["t"] == "Strong":
            following = plain_text(inlines[index + 1 : index + 2])
            if plain_text([inline]).rstrip().endswith(":") or following.startswith(":"):
                inline = {"t": "Span", "c": [_attributes(LEAD_IN), inline["c"]]}
        marked.append(inline)
        line_start = inline["t"] in BREAKS
    return marked


def _lines(inlines: list[dict]) -> list[list[dict]]:
    lines: list[list[dict]] = [[]]
    for inline in inlines:
        if inline["t"] in BREAKS:
            lines.append([])
        else:
            lines[-1].append(inline)
    return [line for line in lines if line]


def _unwrap(inlines: list[dict]) -> list[dict]:
    """Remove bold and italics around parts of a line: its style decides the weight."""
    unwrapped = []
    for inline in inlines:
        if inline["t"] in ("Strong", "Emph"):
            unwrapped.extend(_unwrap(inline["c"]))
        else:
            unwrapped.append(inline)
    return unwrapped


def _keep_lines(inlines: list[dict]) -> list[dict]:
    return [{"t": "LineBreak"} if i["t"] == "SoftBreak" else i for i in inlines]


def _keep_short_lines(inlines: list[dict]) -> list[dict]:
    short = all(len(plain_text(line)) <= SHORT_LINE_MAX_CHARS for line in _lines(inlines))
    return _keep_lines(inlines) if short else inlines


def _header(level: int, inlines: list[dict], attributes: list | None = None) -> dict:
    return {"t": "Header", "c": [level, attributes or ["", [], []], _unwrap(inlines)]}


def _attributes(style: str) -> list:
    return ["", [], [["custom-style", style]]]


def _styled(style: str, inlines: list[dict]) -> dict:
    return _styled_blocks(style, [{"t": "Para", "c": inlines}])


def _styled_blocks(style: str, blocks: list[dict]) -> dict:
    return {"t": "Div", "c": [_attributes(style), blocks]}


def _empty_paragraph(style_id: str) -> dict:
    """An empty paragraph that only shows its style's border; pandoc drops empty ones."""
    xml = f'<w:p><w:pPr><w:pStyle w:val="{style_id}"/></w:pPr></w:p>'
    return {"t": "RawBlock", "c": ["openxml", xml]}
