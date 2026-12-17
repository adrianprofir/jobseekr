"""Build tracker/data/default-reference.docx, the look of exports without a template.

Run it inside the image, which has pandoc, after changing a style below:

    docker compose run --rm --entrypoint "" --user "$(id -u)" -v "$PWD:/app" web \
        python scripts/build_default_reference.py

It writes the styles below over pandoc's own reference document.
"""

import io
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tracker import authored_structure as structure  # noqa: E402
from tracker.authored_reference import (  # noqa: E402
    DEFAULT_REFERENCE,
    KEEP_WITH_NEXT,
    ROLE_STYLES,
    horizontal_rule,
    to_xml,
    write_derived_styles,
    write_style,
)
from tracker.authored_styles import Formatting, read_part, w  # noqa: E402

FONT = "Aptos"
# Word versions without Aptos pick this one, which every version has.
FALLBACK_FONT = "Calibri"
NAVY = "17365D"
SLATE = "3F5368"
GREY = "505050"
INK = "1F1F1F"

# Sizes are in half points; spacing and indents are in twentieths of a point.
STYLES = {
    "title": {"size": 44, "bold": True, "color": NAVY, "after": 20},
    "headline": {"size": 22, "bold": True, "color": SLATE, "after": 40},
    "contact": {"size": 18, "color": GREY, "after": 40},
    "section": {
        "size": 21, "bold": True, "caps": True, "color": NAVY, "before": 200, "after": 80,
        "rule": True,
    },
    "role": {"size": 21, "bold": True, "color": INK, "before": 100, "after": 0},
    "company": {"size": 19, "bold": True, "color": SLATE, "after": 50},
    "body": {"size": 19, "color": INK, "after": 80},
    "list": {"size": 19, "color": INK, "after": 40, "indent": (284, 198)},
}  # fmt: skip
PAGE = {"w": 11906, "h": 16838}  # A4
MARGIN = 936  # 0.65 inch


def formatting(size, color, after, before=0, bold=False, caps=False, rule=False, indent=None):
    look = Formatting()
    look.set_run("rFonts", ascii=FONT, hAnsi=FONT, eastAsia=FONT, cs=FONT)
    look.set_run("color", val=color)
    look.set_run("sz", val=size)
    look.set_run("szCs", val=size)
    if bold:
        look.set_run("b")
    if caps:
        look.set_run("caps")
        look.set_run("spacing", val=8)
    look.set_paragraph("spacing", before=before, after=after, line=247, lineRule="auto")
    if rule:
        look.paragraph["pBdr"] = horizontal_rule(color).paragraph["pBdr"]
    if indent:
        look.set_paragraph("ind", left=indent[0], hanging=indent[1])
    return look


def build_styles(root):
    looks = {role: formatting(**options) for role, options in STYLES.items()}
    write_style(root, "Normal", looks["body"])
    for role, names in ROLE_STYLES.items():
        for name in names:
            write_style(root, name, looks[role], keep_next=role in KEEP_WITH_NEXT)
    write_derived_styles(root, looks["body"], looks["list"], NAVY)
    plain_table(root)
    lead_in = Formatting()
    lead_in.set_run("b")
    lead_in.set_run("color", val=NAVY)
    write_style(root, structure.LEAD_IN, lead_in)
    link = Formatting()
    link.set_run("color", val="1F4E79")
    write_style(root, "Hyperlink", link)


def plain_table(root):
    """Align tables with the text, with a thin line under the header row."""
    table = next(s for s in root.findall(w("style")) if s.get(w("styleId")) == "Table")
    for margin in table.findall(f"{w('tblPr')}/{w('tblCellMar')}/{w('left')}"):
        margin.set(w("w"), "0")
    for border in table.iter(w("bottom")):
        if border.get(w("val")) == "single":
            border.set(w("sz"), "4")
            border.set(w("color"), "auto")


def page_setup():
    root = ET.Element(w("document"))
    section = ET.SubElement(ET.SubElement(root, w("body")), w("sectPr"))
    ET.SubElement(section, w("pgSz"), {w(key): str(val) for key, val in PAGE.items()})
    margins = dict.fromkeys(("top", "right", "bottom", "left"), MARGIN)
    margins |= {"header": 567, "footer": 567, "gutter": 0}
    ET.SubElement(section, w("pgMar"), {w(key): str(val) for key, val in margins.items()})
    return root


def font_table(root):
    font = ET.SubElement(root, w("font"), {w("name"): FONT})
    for name, val in (
        ("altName", FALLBACK_FONT), ("charset", "00"), ("family", "swiss"), ("pitch", "variable")
    ):  # fmt: skip
        ET.SubElement(font, w(name), {w("val"): val})


def main():
    command = ["pandoc", "--print-default-data-file", "reference.docx"]
    pandoc_reference = subprocess.run(command, check=True, capture_output=True).stdout
    with zipfile.ZipFile(io.BytesIO(pandoc_reference)) as source:
        styles = read_part(source, "word/styles.xml")
        fonts = read_part(source, "word/fontTable.xml")
        build_styles(styles)
        font_table(fonts)
        replaced = {
            "word/styles.xml": to_xml(styles),
            "word/fontTable.xml": to_xml(fonts),
            "word/document.xml": to_xml(page_setup()),
        }
        with zipfile.ZipFile(DEFAULT_REFERENCE, "w", zipfile.ZIP_DEFLATED) as out:
            for name in source.namelist():
                # A fixed timestamp keeps the file identical when nothing changed.
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                out.writestr(info, replaced.get(name) or source.read(name))
    print("wrote", DEFAULT_REFERENCE)


if __name__ == "__main__":
    main()
