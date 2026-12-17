"""Build pandoc reference DOCX files with list, heading and table styles."""

from __future__ import annotations

import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from pathlib import Path

DEFAULT_REFERENCE = Path(__file__).resolve().parent / "data" / "default-reference.docx"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WORD_NS = {"w": W_NS}
ET.register_namespace("w", W_NS)
STYLE_ID = f"{{{W_NS}}}styleId"

# Pandoc looks up these paragraph styles in the reference document.
STRUCTURE_STYLE_IDS = frozenset(
    {
        "Heading1",
        "Heading2",
        "Heading3",
        "Heading4",
        "Heading5",
        "Heading6",
        "Title",
        "Subtitle",
        "BodyText",
        "FirstParagraph",
        "Compact",
        "ListParagraph",
        "BlockText",
        "FootnoteText",
        "DefinitionTerm",
        "Definition",
        "Caption",
        "Table",
        "SourceCode",
        "VerbatimChar",
    }
)

ZIP_PARTS_FROM_BASE = (
    "word/numbering.xml",
    "[Content_Types].xml",
)


def _style_ids(styles_xml: bytes) -> set[str]:
    root = ET.fromstring(styles_xml)
    ids: set[str] = set()
    for style in root.findall("w:style", WORD_NS):
        style_id = style.get(STYLE_ID)
        if style_id:
            ids.add(style_id)
    return ids


def _merge_styles(user_styles: bytes, base_styles: bytes) -> bytes:
    user_root = ET.fromstring(user_styles)
    base_root = ET.fromstring(base_styles)
    present = _style_ids(user_styles)
    for style in base_root.findall("w:style", WORD_NS):
        style_id = style.get(STYLE_ID)
        if style_id in STRUCTURE_STYLE_IDS and style_id not in present:
            user_root.append(style)
    return ET.tostring(user_root, encoding="utf-8", xml_declaration=True)


def _write_merged_docx(user_path: Path, base_path: Path, dest: Path) -> None:
    with zipfile.ZipFile(user_path, "r") as user_zip:
        user_names = set(user_zip.namelist())
        with tempfile.TemporaryDirectory() as tmp:
            extract_dir = Path(tmp) / "docx"
            user_zip.extractall(extract_dir)
            with zipfile.ZipFile(base_path, "r") as base_zip:
                for part in ZIP_PARTS_FROM_BASE:
                    if part not in user_names:
                        dest_part = extract_dir / part
                        dest_part.parent.mkdir(parents=True, exist_ok=True)
                        dest_part.write_bytes(base_zip.read(part))
                user_styles_path = extract_dir / "word/styles.xml"
                base_styles = base_zip.read("word/styles.xml")
                if user_styles_path.is_file():
                    merged = _merge_styles(user_styles_path.read_bytes(), base_styles)
                    user_styles_path.write_bytes(merged)
                elif (extract_dir / "word").is_dir():
                    (extract_dir / "word/styles.xml").write_bytes(base_styles)
            with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as out:
                for path in sorted(extract_dir.rglob("*")):
                    if path.is_file():
                        out.write(path, path.relative_to(extract_dir).as_posix())


def prepared_reference_path(user_path: Path) -> Path:
    """Return a reference DOCX path (temporary file unless user_path is the default)."""
    user_path = user_path.resolve()
    if user_path == DEFAULT_REFERENCE.resolve():
        return user_path
    fd, name = tempfile.mkstemp(suffix=".docx")
    os.close(fd)
    tmp = Path(name)
    _write_merged_docx(user_path, DEFAULT_REFERENCE, tmp)
    return tmp


@contextmanager
def open_prepared_reference(user_path: Path):
    prepared = prepared_reference_path(user_path)
    own_temp = prepared != user_path.resolve()
    try:
        yield prepared
    finally:
        if own_temp:
            prepared.unlink(missing_ok=True)
