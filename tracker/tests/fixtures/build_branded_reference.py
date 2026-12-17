"""One-off helper to rebuild branded-reference.docx (run locally with pandoc default in data/)."""

import re
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / "data" / "default-reference.docx"
OUT = Path(__file__).resolve().parent / "branded-reference.docx"
TMP = Path(__file__).resolve().parent / "_branded_build"


def main() -> None:
    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir()
    with zipfile.ZipFile(DEFAULT) as zf:
        zf.extractall(TMP)
    styles = (TMP / "word/styles.xml").read_text(encoding="utf-8")
    styles = styles.replace('w:ascii="Calibri"', 'w:ascii="Palatino Linotype"', 1)
    styles = re.sub(
        r"(<w:style w:type=\"paragraph\" w:styleId=\"Heading1\">.*?<w:rPr>)",
        r'\1<w:color w:val="C00000"/><w:sz w:val="40"/>',
        styles,
        count=1,
        flags=re.S,
    )
    styles = re.sub(
        r'(<w:style w:type="paragraph" w:styleId="Heading2">.*?<w:rFonts )w:ascii="[^"]*"',
        r'\1w:ascii="Century Gothic" w:hAnsi="Century Gothic"',
        styles,
        count=1,
        flags=re.S,
    )
    (TMP / "word/styles.xml").write_text(styles, encoding="utf-8")
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(TMP.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(TMP).as_posix())
    shutil.rmtree(TMP)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
