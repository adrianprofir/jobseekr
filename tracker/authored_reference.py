"""Build the reference DOCX that gives pandoc's output its look.

Pandoc only uses its own style names, so an uploaded template is adapted first: the looks
found in it (see authored_styles) are written to the styles pandoc uses, and styles it
lacks are added from the built-in default. Headers, footers, page size and margins stay.
"""

from __future__ import annotations

import copy
import io
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import authored_structure as structure
from .authored_styles import (
    ROLES,
    Formatting,
    TemplateLooks,
    guess_roles,
    read_part,
    read_template,
    value,
    w,
)

DEFAULT_REFERENCE = Path(__file__).resolve().parent / "data" / "default-reference.docx"

# The Word styles each part of a CV is written with. Names, not ids: ids are translated in
# localised Word versions ("Overskrift1"), names are not.
ROLE_STYLES = {
    "title": (structure.TITLE,),
    "headline": (structure.HEADLINE,),
    "contact": (structure.CONTACT,),
    "section": ("Heading 1",),
    "role": ("Heading 2",),
    "company": ("Heading 3", "Heading 4", "Heading 5", "Heading 6"),
    "body": ("Body Text", "First Paragraph", "Compact"),
    "list": (structure.LIST_ITEM,),
}
KEEP_WITH_NEXT = {"title", "headline", "contact", "section", "role", "company"}

# Running text in a letter needs more air than the dense body text of a CV.
LETTER_MIN_SIZE = 20
LETTER_SPACE_AFTER = 160
LETTER_LIST_SPACE_AFTER = 80
LETTER_OPENING_SPACE_BEFORE = 280

# Word rejects files whose properties are not in schema order.
PARAGRAPH_ORDER = [
    "keepNext", "keepLines", "widowControl", "suppressLineNumbers", "pBdr", "shd",
    "suppressAutoHyphens", "kinsoku", "wordWrap", "overflowPunct", "topLinePunct", "autoSpaceDE",
    "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid", "spacing", "ind", "contextualSpacing",
    "mirrorIndents", "suppressOverlap", "jc", "textDirection", "textAlignment", "outlineLvl",
]  # fmt: skip
RUN_ORDER = [
    "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "outline",
    "shadow", "emboss", "imprint", "snapToGrid", "vanish", "color", "spacing", "w", "kern",
    "position", "sz", "szCs", "u", "effect", "bdr", "shd", "fitText", "rtl", "cs", "em",
]  # fmt: skip

# Pandoc numbers its own list definitions from here; lower ids come from the template.
PANDOC_FIRST_LIST_ID = 990
MIN_LIST_HANGING = 170
MIN_ORDERED_HANGING = 300


@dataclass
class PreparedReference:
    path: Path
    header_rule: bool = False


@contextmanager
def open_prepared_reference(
    user_path: Path, style_map: dict[str, str] | None = None
) -> Iterator[PreparedReference]:
    """Yield a reference document for pandoc, adapted from the uploaded template.

    ``style_map`` holds the user's choice of look per CV part; parts without a valid choice
    use the best guess.
    """
    if user_path.resolve() == DEFAULT_REFERENCE:
        yield PreparedReference(DEFAULT_REFERENCE)
        return
    template = read_template(user_path)
    roles = effective_roles(template, style_map)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "reference.docx"
        header_rule = _write_reference(user_path, path, template, roles)
        yield PreparedReference(path, header_rule)


def effective_roles(template: TemplateLooks, style_map: dict[str, str] | None) -> dict[str, str]:
    roles = guess_roles(template)
    for role, key in (style_map or {}).items():
        if role in roles and (not key or template.get(key)):
            roles[role] = key
    return roles


def _write_reference(
    source: Path, destination: Path, template: TemplateLooks, roles: dict[str, str]
) -> bool:
    with zipfile.ZipFile(source) as archive, zipfile.ZipFile(DEFAULT_REFERENCE) as base:
        styles = read_part(archive, "word/styles.xml")
        _add_missing_styles(styles, read_part(base, "word/styles.xml"))
        header_rule = _apply_looks(styles, template, roles)
        replaced = {
            "word/styles.xml": to_xml(styles),
            "word/document.xml": to_xml(_page_setup_only(read_part(archive, "word/document.xml"))),
        }
        names = set(archive.namelist())
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as out:
            for name in sorted(names):
                if not name.endswith("/"):
                    out.writestr(name, replaced.get(name) or archive.read(name))
            if "word/numbering.xml" not in names:
                out.writestr("word/numbering.xml", base.read("word/numbering.xml"))
    return header_rule


def to_xml(root: ET.Element) -> bytes:
    """Serialise without Word's optional extensions.

    ElementTree drops namespace declarations that only mc:Ignorable refers to, and Word
    calls such a file corrupt. The extensions carry nothing the export needs.
    """
    for element in list(root.iter()):
        for name in [n for n in element.attrib if _is_extension(n)]:
            del element.attrib[name]
        for child in [c for c in element if _is_extension(c.tag)]:
            element.remove(child)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _is_extension(name: str) -> bool:
    return name.startswith("{http://schemas.microsoft.com/") or "markup-compatibility" in name


def _page_setup_only(document: ET.Element) -> ET.Element:
    """Keep the page size, margins, header and footer, in one column, and drop the text."""
    root = ET.Element(w("document"))
    body = ET.SubElement(root, w("body"))
    sections = list(document.iter(w("sectPr")))
    section = copy.deepcopy(sections[-1]) if sections else ET.Element(w("sectPr"))
    for columns in section.findall(w("cols")):
        section.remove(columns)
    body.append(section)
    return root


def _styles_by_name(root: ET.Element) -> dict[str, ET.Element]:
    return {(value(s.find(w("name"))) or "").lower(): s for s in root.findall(w("style"))}


def _add_missing_styles(root: ET.Element, base: ET.Element) -> None:
    present = _styles_by_name(root)
    ids = {style.get(w("styleId")) for style in root.findall(w("style"))}
    renamed = {
        style.get(w("styleId")): present[name].get(w("styleId"))
        for name, style in _styles_by_name(base).items()
        if name in present
    }
    for name, style in _styles_by_name(base).items():
        if name in present or style.get(w("styleId")) in ids:
            continue
        style = copy.deepcopy(style)
        style.attrib.pop(w("default"), None)
        for reference in ("basedOn", "next", "link"):
            element = style.find(w(reference))
            if value(element) in renamed:
                element.set(w("val"), renamed[value(element)])
        root.append(style)


def _apply_looks(root: ET.Element, template: TemplateLooks, roles: dict[str, str]) -> bool:
    """Write the looks to pandoc's styles; returns whether the name block ends in a line."""
    if not template.looks:
        return False  # An empty document with styles only: use those as they are.
    looks = {role: template.get(key) for role, key in roles.items()}
    body = looks["body"].formatting if looks["body"] else template.looks[0].formatting
    written = {}
    for role in ROLES:
        look = looks[role]
        formatting = look.formatting.copy() if look else _derive(role, body)
        _fit_to_page(role, formatting)
        written[role] = formatting
        for name in ROLE_STYLES[role]:
            write_style(root, name, formatting, keep_next=role in KEEP_WITH_NEXT)
    accent = written["section"].color or "808080"
    write_derived_styles(root, written["body"], written["list"], accent)

    lead_in = Formatting()
    lead_in.set_run("b")
    colors = [p.lead_in_color for p in template.paragraphs if p.lead_in_color]
    if colors:
        lead_in.set_run("color", val=max(colors, key=colors.count))
    write_style(root, structure.LEAD_IN, lead_in)
    if link := next((p.link for p in template.paragraphs if p.link), None):
        properties = {name: e for name, e in link.run.items() if name in ("color", "u")}
        write_style(root, "Hyperlink", Formatting(run=properties))

    title, section = looks["title"], looks["section"]
    header_rule = next(
        (
            formatting
            for position, formatting in template.rules
            if title and title.first < position <= (section.first if section else title.first + 4)
        ),
        None,
    )
    if header_rule:
        write_style(root, structure.HEADER_RULE, header_rule)
    return header_rule is not None


def _derive(role: str, body: Formatting) -> Formatting:
    """A matching look for a part the template does not show."""
    formatting = body.copy()
    if role == "list":
        formatting.set_paragraph("ind", left=284, hanging=198)
    elif role not in ("contact", "body"):
        formatting.set_run("b")
        if role == "title":
            formatting.set_run("sz", val=max(40, body.size + 12))
        elif role == "section":
            formatting.set_run("caps")
            formatting.set_paragraph("spacing", before=180, after=60)
    return formatting


def _fit_to_page(role: str, formatting: Formatting) -> None:
    # Text from a dark sidebar or banner would be invisible on the white page.
    color = formatting.color
    if color and min(bytes.fromhex(color)) > 0xD8 and "shd" not in formatting.paragraph:
        formatting.run.pop("color")
    if role == "list":
        left = formatting.number("paragraph", "ind", "left")
        hanging = formatting.number("paragraph", "ind", "hanging")
        left = left or formatting.number("paragraph", "ind", "start")
        hanging = max(hanging, MIN_LIST_HANGING)
        formatting.set_paragraph("ind", left=max(left, hanging), hanging=hanging)
    else:
        # Indents belong to where the text sat, such as a column or a table cell.
        formatting.paragraph.pop("ind", None)


def write_derived_styles(root: ET.Element, body: Formatting, item: Formatting, accent: str) -> None:
    """Write the styles that follow from the main ones: letters, tables and lines."""
    text = _airier(body, LETTER_SPACE_AFTER)
    text.paragraph.pop("ind", None)
    write_style(root, structure.LETTER_TEXT, text)
    write_style(root, structure.LETTER_LIST_ITEM, _airier(item, LETTER_LIST_SPACE_AFTER))
    opening = text.copy()
    _set_spacing(opening, before=LETTER_OPENING_SPACE_BEFORE)
    write_style(root, structure.LETTER_OPENING, opening)

    heading = body.copy()
    heading.paragraph.pop("ind", None)
    heading.set_run("b")
    _set_spacing(heading, before=80)
    write_style(root, structure.TABLE_HEADING, heading)
    write_style(root, structure.HORIZONTAL_RULE, horizontal_rule(accent))


def _airier(formatting: Formatting, space_after: int) -> Formatting:
    airier = formatting.copy()
    size = max(formatting.size, LETTER_MIN_SIZE)
    airier.set_run("sz", val=size)
    airier.set_run("szCs", val=size)
    _set_spacing(airier, after=max(formatting.number("paragraph", "spacing", "after"), space_after))
    return airier


def _set_spacing(formatting: Formatting, **spacing: int) -> None:
    element = formatting.paragraph.setdefault("spacing", ET.Element(w("spacing")))
    for name, twips in spacing.items():
        element.set(w(name), str(twips))


def horizontal_rule(color: str) -> Formatting:
    formatting = Formatting()
    borders = ET.Element(w("pBdr"))
    ET.SubElement(
        borders, w("bottom"), {w("val"): "single", w("sz"): "4", w("space"): "1", w("color"): color}
    )
    formatting.paragraph["pBdr"] = borders
    formatting.set_paragraph("spacing", before=0, after=100, line=120, lineRule="exact")
    return formatting


def write_style(
    root: ET.Element, name: str, formatting: Formatting, *, keep_next: bool = False
) -> None:
    """Make a style look exactly like ``formatting``, creating the style when it is new."""
    style = _styles_by_name(root).get(name.lower())
    character = name in (structure.LEAD_IN, "Hyperlink")
    if style is None:
        kind = "character" if character else "paragraph"
        attributes = {w("type"): kind, w("customStyle"): "1", w("styleId"): name.replace(" ", "")}
        style = ET.SubElement(root, w("style"), attributes)
        ET.SubElement(style, w("name"), {w("val"): name})
        ET.SubElement(style, w("qFormat"))
    # The formatting is complete, so nothing may be inherited from a parent style.
    for part in ("basedOn", "pPr", "rPr"):
        for element in style.findall(w(part)):
            style.remove(element)

    paragraph = dict(formatting.paragraph)
    if keep_next:
        paragraph["keepNext"] = ET.Element(w("keepNext"))
        paragraph["keepLines"] = ET.Element(w("keepLines"))
    if name.startswith("Heading "):
        paragraph["outlineLvl"] = ET.Element(w("outlineLvl"), {w("val"): str(int(name[-1]) - 1)})
    if not character:
        _append_properties(style, "pPr", paragraph, PARAGRAPH_ORDER)
    _append_properties(style, "rPr", formatting.run, RUN_ORDER)


def _append_properties(style: ET.Element, part: str, properties: dict, order: list[str]) -> None:
    element = ET.SubElement(style, w(part))
    for name in order:
        if name in properties:
            element.append(copy.deepcopy(properties[name]))


def indent_lists(docx: bytes) -> bytes:
    """Give pandoc's lists the indent of the list style; pandoc hard-codes wide ones."""
    with zipfile.ZipFile(io.BytesIO(docx)) as archive:
        styles = read_part(archive, "word/styles.xml")
        numbering = read_part(archive, "word/numbering.xml")
        style = _styles_by_name(styles).get(structure.LIST_ITEM.lower())
        indent = style.find(f"{w('pPr')}/{w('ind')}") if style is not None else None
        if numbering is None or indent is None:
            return docx
        left, hanging = int(value(indent, "left")), int(value(indent, "hanging"))
        for abstract in numbering.findall(w("abstractNum")):
            if int(abstract.get(w("abstractNumId"))) >= PANDOC_FIRST_LIST_ID:
                _indent_levels(abstract, left, hanging)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as out:
            for info in archive.infolist():
                content = archive.read(info)
                if info.filename == "word/numbering.xml":
                    content = to_xml(numbering)
                out.writestr(info.filename, content)
    return output.getvalue()


def _indent_levels(abstract: ET.Element, left: int, hanging: int) -> None:
    for level in abstract.findall(w("lvl")):
        ordered = value(level.find(w("numFmt"))) not in ("bullet", None)
        # Numbers are wider than bullets; both keep the same distance to the margin.
        width = max(hanging, MIN_ORDERED_HANGING) if ordered else hanging
        step = int(level.get(w("ilvl"))) * max(hanging, MIN_ORDERED_HANGING)
        indent = level.find(f"{w('pPr')}/{w('ind')}")
        if indent is not None:
            indent.set(w("left"), str(left - hanging + width + step))
            indent.set(w("hanging"), str(width))
