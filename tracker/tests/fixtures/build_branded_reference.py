"""One-off helper to rebuild branded-reference.docx (run locally with pandoc default in data/)."""

import shutil
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "data" / "default-reference.docx"
OUT = Path(__file__).resolve().parent / "branded-reference.docx"
TMP = Path(__file__).resolve().parent / "_branded_build"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WORD_NS = {"w": W_NS}
STYLE_ID = f"{{{W_NS}}}styleId"


def _find_style(root: ET.Element, style_id: str) -> ET.Element | None:
    for style in root.findall("w:style", WORD_NS):
        if style.get(STYLE_ID) == style_id:
            return style
    return None


def _r_pr(style: ET.Element) -> ET.Element:
    r_pr = style.find("w:rPr", WORD_NS)
    if r_pr is None:
        r_pr = ET.SubElement(style, f"{{{W_NS}}}rPr")
    return r_pr


def _r_fonts(r_pr: ET.Element) -> ET.Element:
    fonts = r_pr.find("w:rFonts", WORD_NS)
    if fonts is None:
        fonts = ET.SubElement(r_pr, f"{{{W_NS}}}rFonts")
    return fonts


def main() -> None:
    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir()
    with zipfile.ZipFile(DEFAULT) as zf:
        zf.extractall(TMP)
    styles_path = TMP / "word/styles.xml"
    root = ET.fromstring(styles_path.read_bytes())
    body_text = _find_style(root, "BodyText")
    if body_text is not None:
        fonts = _r_fonts(_r_pr(body_text))
        fonts.set(f"{{{W_NS}}}ascii", "Palatino Linotype")
        fonts.set(f"{{{W_NS}}}hAnsi", "Palatino Linotype")
    heading1 = _find_style(root, "Heading1")
    if heading1 is not None:
        r_pr = _r_pr(heading1)
        color = r_pr.find("w:color", WORD_NS)
        if color is None:
            color = ET.SubElement(r_pr, f"{{{W_NS}}}color")
        color.set(f"{{{W_NS}}}val", "C00000")
        size = r_pr.find("w:sz", WORD_NS)
        if size is None:
            size = ET.SubElement(r_pr, f"{{{W_NS}}}sz")
        size.set(f"{{{W_NS}}}val", "40")
    heading2 = _find_style(root, "Heading2")
    if heading2 is not None:
        fonts = _r_fonts(_r_pr(heading2))
        fonts.set(f"{{{W_NS}}}ascii", "Century Gothic")
        fonts.set(f"{{{W_NS}}}hAnsi", "Century Gothic")
    ET.register_namespace("w", W_NS)
    styles_path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(TMP.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(TMP).as_posix())
    shutil.rmtree(TMP)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
