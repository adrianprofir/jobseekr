"""Read how a Word file looks, and work out which part of a CV each look belongs to.

Word CVs rarely use the styles pandoc writes to (Title, Heading 1, Body Text...). They use
their own styles ("CV Name") or format plain paragraphs by hand. This module therefore
compares what paragraphs end up looking like: document defaults, then the style and the
styles it is based on, then formatting applied directly. Paragraphs that look the same form
a ``Look``, and ``guess_roles`` picks a look for each part of a CV.
"""

from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from .authored_structure import CONTACT_RE

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
ET.register_namespace("w", W_NS)
ET.register_namespace("r", R_NS)

# A CV is far smaller; this stops a crafted file from filling the memory.
MAX_PART_BYTES = 20 * 1024 * 1024

# Formatting that belongs to one spot in the template, not to a reusable look.
SKIPPED_PARAGRAPH = {
    "pStyle", "rPr", "sectPr", "numPr", "framePr", "outlineLvl", "keepNext", "keepLines",
    "pageBreakBefore", "cnfStyle", "textboxTightWrap", "tabs", "divId", "pPrChange",
}  # fmt: skip
SKIPPED_RUN = {"rStyle", "noProof", "lang", "webHidden", "rPrChange", "highlight", "vertAlign"}
# These hold several independent settings in one element, so they merge per attribute.
MERGED_PER_ATTRIBUTE = {"spacing", "ind", "rFonts"}
FONT_SLOTS = ("ascii", "hAnsi", "eastAsia", "cs")

BULLET_RE = re.compile(r"^\s*[•·▪▫◦●○■□‣⁃➢✓–-]\s")
HEADING_MAX_CHARS = 80


class TemplateError(Exception):
    """The uploaded Word file cannot be used as a style template."""


def w(name: str) -> str:
    return f"{{{W_NS}}}{name}"


def value(element: ET.Element | None, name: str = "val") -> str | None:
    return element.get(w(name)) if element is not None else None


def read_part(archive: zipfile.ZipFile, name: str) -> ET.Element | None:
    """Parse one XML part of a Word file, or return None when the file does not have it."""
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_PART_BYTES:
        raise TemplateError("This Word file is too large to use as a style template.")
    try:
        return ET.fromstring(archive.read(info))
    except (ET.ParseError, zipfile.BadZipFile, RuntimeError, ValueError, OSError) as exc:
        raise TemplateError("This file could not be read as a Word document.") from exc


@dataclass
class Formatting:
    """Resolved paragraph and character properties, keyed by their WordprocessingML name."""

    paragraph: dict[str, ET.Element] = field(default_factory=dict)
    run: dict[str, ET.Element] = field(default_factory=dict)

    def copy(self) -> Formatting:
        return Formatting(copy.deepcopy(self.paragraph), copy.deepcopy(self.run))

    def add_paragraph(self, properties: ET.Element | None) -> None:
        _merge(self.paragraph, properties, SKIPPED_PARAGRAPH)

    def add_run(self, properties: ET.Element | None) -> None:
        _merge(self.run, properties, SKIPPED_RUN)

    def set_run(self, name: str, **attributes) -> None:
        self.run[name] = _element(name, attributes)

    def set_paragraph(self, name: str, **attributes) -> None:
        self.paragraph[name] = _element(name, attributes)

    def is_on(self, name: str) -> bool:
        element = self.run.get(name)
        return element is not None and value(element) not in ("0", "false", "off", "none")

    def number(self, part: str, name: str, attribute: str = "val") -> int:
        return _number(value(getattr(self, part).get(name), attribute))

    @property
    def size(self) -> int:
        """Font size in half points."""
        return self.number("run", "sz") or 20

    @property
    def font(self) -> str:
        return value(self.run.get("rFonts"), "ascii") or ""

    @property
    def color(self) -> str:
        color = (value(self.run.get("color")) or "").upper()
        return color if re.fullmatch(r"[0-9A-F]{6}", color) else ""

    @property
    def alignment(self) -> str:
        alignment = value(self.paragraph.get("jc")) or "left"
        return {"start": "left", "end": "right"}.get(alignment, alignment)

    @property
    def has_rule(self) -> bool:
        borders = self.paragraph.get("pBdr")
        bottom = borders.find(w("bottom")) if borders is not None else None
        return bottom is not None and value(bottom) not in (None, "none", "nil")


def _element(name: str, attributes: dict) -> ET.Element:
    return ET.Element(w(name), {w(key): str(val) for key, val in attributes.items()})


def _number(text: str | None) -> int:
    try:
        return round(float(text or 0))
    except ValueError:
        return 0


def _merge(target: dict, properties: ET.Element | None, skipped: set[str]) -> None:
    for child in properties if properties is not None else ():
        namespace, _, name = child.tag.rpartition("}")
        if namespace != f"{{{W_NS}" or name in skipped:
            continue
        if name not in MERGED_PER_ATTRIBUTE or name not in target:
            target[name] = copy.deepcopy(child)
            continue
        merged = target[name].attrib
        if name == "rFonts":
            # A font name replaces an inherited theme font, and the other way around.
            for slot in FONT_SLOTS:
                theme = "cstheme" if slot == "cs" else f"{slot}Theme"
                if child.get(w(slot)) or child.get(w(theme)):
                    merged.pop(w(slot), None)
                    merged.pop(w(theme), None)
        elif name == "ind" and (child.get(w("hanging")) or child.get(w("firstLine"))):
            merged.pop(w("hanging"), None)
            merged.pop(w("firstLine"), None)
        merged.update(child.attrib)


class StyleSheet:
    """Resolves the effective formatting of styles in word/styles.xml."""

    def __init__(self, root: ET.Element, theme: ET.Element | None = None):
        self.root = root
        self.by_id = {style.get(w("styleId")): style for style in root.findall(w("style"))}
        self.default_id = next(
            (
                style_id
                for style_id, style in self.by_id.items()
                if style.get(w("type")) == "paragraph" and style.get(w("default")) in ("1", "true")
            ),
            None,
        )
        self.theme_fonts = {}
        for kind in ("major", "minor") if theme is not None else ():
            latin = theme.find(f".//{{{A_NS}}}{kind}Font/{{{A_NS}}}latin")
            if latin is not None and latin.get("typeface"):
                self.theme_fonts[kind] = latin.get("typeface")

    def name(self, style_id: str | None) -> str:
        return value(self.by_id[style_id].find(w("name"))) or "" if style_id in self.by_id else ""

    def chain(self, style_id: str | None) -> list[ET.Element]:
        """The style and everything it is based on, most general first."""
        chain: list[ET.Element] = []
        while style_id in self.by_id and self.by_id[style_id] not in chain:
            chain.append(self.by_id[style_id])
            style_id = value(chain[-1].find(w("basedOn")))
        return chain[::-1]

    def resolve(self, style_id: str | None) -> Formatting:
        formatting = Formatting()
        defaults = w("docDefaults")
        formatting.add_paragraph(self.root.find(f"{defaults}/{w('pPrDefault')}/{w('pPr')}"))
        formatting.add_run(self.root.find(f"{defaults}/{w('rPrDefault')}/{w('rPr')}"))
        for style in self.chain(style_id):
            formatting.add_paragraph(style.find(w("pPr")))
            formatting.add_run(style.find(w("rPr")))
        return formatting

    def use_real_fonts(self, formatting: Formatting) -> None:
        """Replace theme font references with the name of the font."""
        fonts = formatting.run.get("rFonts")
        if fonts is None:
            return
        for slot in FONT_SLOTS:
            theme = fonts.attrib.pop(w("cstheme" if slot == "cs" else f"{slot}Theme"), None)
            if not theme or slot in ("eastAsia", "cs"):
                continue
            kind = "major" if theme.startswith("major") else "minor"
            if kind in self.theme_fonts:
                fonts.set(w(slot), self.theme_fonts[kind])


@dataclass
class Paragraph:
    style_name: str
    text: str
    formatting: Formatting
    is_list: bool
    lead_in_color: str = ""
    link: Formatting | None = None


@dataclass
class Look:
    """Paragraphs of the template that look the same."""

    key: str
    style_name: str
    formatting: Formatting
    paragraphs: list[Paragraph]
    positions: list[int]

    @property
    def first(self) -> int:
        return self.positions[0]

    @property
    def count(self) -> int:
        return len(self.paragraphs)

    @property
    def chars(self) -> int:
        return sum(len(p.text) for p in self.paragraphs)

    @property
    def is_list(self) -> bool:
        return self.paragraphs[0].is_list

    @property
    def is_capitals(self) -> bool:
        return self.formatting.is_on("caps") or all(p.text.isupper() for p in self.paragraphs)

    @property
    def is_short(self) -> bool:
        return self.chars / self.count <= HEADING_MAX_CHARS

    @property
    def label(self) -> str:
        f = self.formatting
        parts = [f"{f.font} {f.size / 2:g} pt".strip()]
        parts += ["bold"] if f.is_on("b") else []
        parts += ["italic"] if f.is_on("i") else []
        parts += ["capitals"] if f.is_on("caps") else []
        parts += [f"#{f.color}"] if f.color else []
        parts += [{"center": "centred", "right": "right-aligned"}.get(f.alignment, "")]
        parts += ["list"] if self.is_list else []
        sample = " ".join(self.paragraphs[0].text.split())
        sample = f"{sample[:40].rstrip()}…" if len(sample) > 40 else sample
        return f"{self.style_name}: {', '.join(p for p in parts if p)} - “{sample}”"


@dataclass
class TemplateLooks:
    looks: list[Look]
    paragraphs: list[Paragraph]
    rules: list[tuple[int, Formatting]]

    def get(self, key: str | None) -> Look | None:
        return next((look for look in self.looks if look.key == key), None)


def read_template(source: Path | IO[bytes]) -> TemplateLooks:
    """Read the looks used in a Word file. Raises TemplateError when it is not one."""
    try:
        archive = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError) as exc:
        raise TemplateError("This file could not be read as a Word document.") from exc
    with archive:
        document = read_part(archive, "word/document.xml")
        styles = read_part(archive, "word/styles.xml")
        theme = read_part(archive, "word/theme/theme1.xml")
        numbering = read_part(archive, "word/numbering.xml")
    if document is None or styles is None:
        raise TemplateError("This file could not be read as a Word document.")

    sheet = StyleSheet(styles, theme)
    list_indents = _list_indents(numbering)
    paragraphs: list[Paragraph] = []
    rules: list[tuple[int, Formatting]] = []
    for element in _walk_paragraphs(document):
        paragraph = _read_paragraph(element, sheet, list_indents)
        if paragraph.text:
            paragraphs.append(paragraph)
        elif paragraph.formatting.has_rule:
            rules.append((len(paragraphs), paragraph.formatting))
    return TemplateLooks(_group(paragraphs), paragraphs, rules)


def _walk_paragraphs(element: ET.Element):
    """Every paragraph in reading order, including tables and text boxes."""
    for child in element:
        if child.tag in (f"{{{MC_NS}}}Fallback", w("del")):
            continue
        if child.tag == w("p"):
            yield child
        yield from _walk_paragraphs(child)


def _walk_runs(element: ET.Element, in_link: bool = False):
    for child in element:
        if child.tag in (w("p"), w("del"), f"{{{MC_NS}}}Fallback"):
            continue
        if child.tag == w("r"):
            yield child, in_link
        yield from _walk_runs(child, in_link or child.tag == w("hyperlink"))


def _run_text(run: ET.Element) -> str:
    parts = []
    for child in run:
        if child.tag == w("t"):
            parts.append(child.text or "")
        elif child.tag in (w("tab"), w("br"), w("cr")):
            parts.append(" ")
    return "".join(parts)


def _list_indents(numbering: ET.Element | None) -> dict[tuple[str, str], ET.Element]:
    """Paragraph properties per (numbering id, level)."""
    if numbering is None:
        return {}
    levels = {
        abstract.get(w("abstractNumId")): {
            level.get(w("ilvl")): level.find(w("pPr")) for level in abstract.findall(w("lvl"))
        }
        for abstract in numbering.findall(w("abstractNum"))
    }
    return {
        (num.get(w("numId")), level): properties
        for num in numbering.findall(w("num"))
        for level, properties in levels.get(value(num.find(w("abstractNumId"))), {}).items()
        if properties is not None
    }


def _read_paragraph(element: ET.Element, sheet: StyleSheet, list_indents: dict) -> Paragraph:
    properties = element.find(w("pPr"))
    style_id = value(properties.find(w("pStyle"))) if properties is not None else None
    style_id = style_id if style_id in sheet.by_id else sheet.default_id
    base = sheet.resolve(style_id)

    numbered = [style.find(f"{w('pPr')}/{w('numPr')}") for style in sheet.chain(style_id)]
    numbered.append(properties.find(w("numPr")) if properties is not None else None)
    numbered = [n for n in numbered if n is not None]
    number_id = next(
        (value(n.find(w("numId"))) for n in reversed(numbered) if n.find(w("numId")) is not None),
        None,
    )
    if number_id and number_id != "0":
        level = value(numbered[-1].find(w("ilvl"))) or "0"
        indent = list_indents.get((number_id, level))
        own = base.paragraph.get("ind") if len(numbered) == 1 else None
        base.add_paragraph(indent)
        if own is not None and properties is not None and properties.find(w("numPr")) is None:
            # Numbering set by the style: an indent on the style itself wins.
            wrapper = ET.Element(w("pPr"))
            wrapper.append(copy.deepcopy(own))
            base.add_paragraph(wrapper)
    base.add_paragraph(properties)

    runs: list[tuple[str, Formatting, bool]] = []
    for run, in_link in _walk_runs(element):
        text = _run_text(run)
        if not text.strip():
            continue
        formatting = base.copy()
        run_properties = run.find(w("rPr"))
        if run_properties is not None:
            character_style = value(run_properties.find(w("rStyle")))
            in_link = in_link or sheet.name(character_style).lower() == "hyperlink"
            for style in sheet.chain(character_style):
                formatting.add_run(style.find(w("rPr")))
            formatting.add_run(run_properties)
        runs.append((text, formatting, in_link))

    text = "".join(_run_text(run) for run, _ in _walk_runs(element)).strip()
    weights: Counter[str] = Counter()
    by_signature: dict[str, Formatting] = {}
    for run_text, formatting, in_link in runs:
        if in_link and any(not link for _, _, link in runs):
            continue
        signature = _signature(formatting.run)
        weights[signature] += len(run_text.strip())
        by_signature.setdefault(signature, formatting)
    main = by_signature[weights.most_common(1)[0][0]] if weights else base

    lead_in = ""
    if len(runs) > 1 and runs[0][1].is_on("b") and not main.is_on("b"):
        bold = ""
        for run_text, formatting, _ in runs:
            if not formatting.is_on("b"):
                break
            bold += run_text
        if bold.rstrip().endswith(":") or text[len(bold.strip()) :].lstrip().startswith(":"):
            lead_in = runs[0][1].color
    link = next((f for _, f, in_link in runs if in_link), None)
    for formatting in (main, *([link] if link else [])):
        sheet.use_real_fonts(formatting)
    return Paragraph(
        style_name=sheet.name(style_id) or "Normal",
        text=text,
        formatting=main,
        is_list=bool(number_id and number_id != "0") or bool(BULLET_RE.match(text)),
        lead_in_color=lead_in,
        link=link,
    )


def _signature(properties: dict[str, ET.Element]) -> str:
    return "".join(
        ET.tostring(properties[name], encoding="unicode").strip() for name in sorted(properties)
    )


def _group(paragraphs: list[Paragraph]) -> list[Look]:
    groups: dict[str, list[int]] = {}
    for index, paragraph in enumerate(paragraphs):
        f = paragraph.formatting
        flags = "+".join(name for name in ("b", "i", "caps") if f.is_on(name))
        parts = (paragraph.style_name, f.font, f.size, flags, f.color, f.alignment)
        key = "|".join(str(part) for part in (*parts, "list" if paragraph.is_list else ""))
        groups.setdefault(key, []).append(index)

    looks = []
    for key, positions in groups.items():
        members = [paragraphs[i] for i in positions]
        # Spacing is often nudged by hand; the look uses the spacing most paragraphs have.
        spacing = Counter(_signature(p.formatting.paragraph) for p in members)
        longest = {
            signature: sum(
                len(p.text) for p in members if _signature(p.formatting.paragraph) == signature
            )
            for signature in spacing
        }
        usual = max(spacing, key=lambda s: (spacing[s], longest[s]))
        typical = next(p for p in members if _signature(p.formatting.paragraph) == usual)
        looks.append(Look(key, members[0].style_name, typical.formatting, members, positions))
    return looks


# The parts of a CV, in the order they are shown for review.
ROLES = ("title", "headline", "contact", "section", "role", "company", "body", "list")


def guess_roles(template: TemplateLooks) -> dict[str, str]:
    """Pick the look for each part of a CV. Parts the template does not have are ""."""
    guess = dict.fromkeys(ROLES, "")
    looks = template.looks
    if not looks:
        return guess

    running = [k for k in looks if not k.is_list]
    body = max(
        [k for k in running if not k.formatting.is_on("b")] or running or looks,
        key=lambda k: k.chars,
    )
    bullets = [k for k in looks if k.is_list and k is not body]
    bullet = max(bullets, key=lambda k: k.count) if bullets else None
    used = {body.key}

    title = _guess_title(running, body)
    if title:
        used.add(title.key)
    start = title.first if title else -1

    def available(k: Look) -> bool:
        return k.key not in used and not k.is_list and k.positions[-1] > start

    builtin = sorted(
        (int(match[1]), k.first, k)
        for k in looks
        if available(k) and (match := re.fullmatch(r"heading ([1-6])", k.style_name.lower()))
    )
    headings = [k for _, _, k in builtin]
    section = headings[0] if headings else _guess_section(list(filter(available, running)), body)
    if section:
        used.add(section.key)

        def below(k: Look) -> bool:
            return available(k) and k.first > section.first and k.is_short

        role = next((k for k in headings if below(k)), None) or _guess_role(
            list(filter(below, running)), body
        )
        if role:
            used.add(role.key)
        company = next((k for k in headings if below(k)), None) or _guess_company(
            template, role, filter(below, running)
        )
        if company:
            used.add(company.key)
    else:
        role = company = None

    headline, contact = _guess_header(template, title, section, used)
    found = {
        "title": title,
        "headline": headline,
        "contact": contact,
        "section": section,
        "role": role,
        "company": company,
        "body": body,
        "list": bullet,
    }
    return {role_name: look.key if look else "" for role_name, look in found.items()}


def _guess_title(looks: list[Look], body: Look) -> Look | None:
    for look in looks:
        if look.style_name.lower() == "title":
            return look
    top = [k for k in looks if k.first < 8 and k is not body and k.is_short]
    larger = [k for k in top if k.formatting.size > body.formatting.size]
    return max(larger, key=lambda k: (k.formatting.size, -k.first), default=None)


def _is_emphasised(look: Look, body: Look) -> bool:
    f = look.formatting
    return (
        f.is_on("b")
        or look.is_capitals
        or f.size > body.formatting.size
        or f.color != body.formatting.color
        or f.is_on("i")
    )


def _guess_section(looks: list[Look], body: Look) -> Look | None:
    def score(look: Look) -> tuple:
        f = look.formatting
        points = 3 * look.is_capitals + 2 * f.has_rule + f.is_on("b")
        points += 2 * bool(re.search(r"section|heading|overskrift", look.style_name, re.I))
        points += f.size > body.formatting.size
        return points, f.size, -look.first

    repeated = [k for k in looks if k.count > 1 and k.is_short and _is_emphasised(k, body)]
    return max(repeated, key=score, default=None)


def _guess_role(looks: list[Look], body: Look) -> Look | None:
    candidates = [k for k in looks if k.count > 1 and _is_emphasised(k, body)]
    return max(
        candidates,
        key=lambda k: (k.formatting.size, k.formatting.is_on("b"), -k.first),
        default=None,
    )


def _guess_company(template: TemplateLooks, role: Look | None, looks) -> Look | None:
    """The look that usually comes right after a role title."""
    if not role:
        return None
    following = {position + 1 for position in role.positions}
    scored = [(len(following.intersection(k.positions)), k) for k in looks]
    hits, look = max(scored, key=lambda item: (item[0], -item[1].first), default=(0, None))
    return look if hits * 2 >= role.count else None


def _guess_header(
    template: TemplateLooks, title: Look | None, section: Look | None, used: set[str]
) -> tuple[Look | None, Look | None]:
    """The headline and contact looks between the name and the first section."""
    if not title:
        return None, None
    end = next((p for p in section.positions if p > title.first), None) if section else None
    end = min(end if end is not None else title.first + 4, title.first + 8)
    zone = [
        k
        for k in template.looks
        if k.key not in used and any(title.first < p < end for p in k.positions)
    ]
    contact = next((k for k in zone if any(CONTACT_RE.search(p.text) for p in k.paragraphs)), None)
    headline = next((k for k in zone if k is not contact and k.is_short), None)
    return headline, contact
