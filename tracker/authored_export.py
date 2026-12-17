"""Export Markdown authored documents to DOCX (pandoc) and PDF (LibreOffice)."""

import json
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from .authored_reference import DEFAULT_REFERENCE, indent_lists, open_prepared_reference
from .authored_structure import structure_document
from .authored_styles import TemplateError
from .models import ExportStyleTemplate

logger = logging.getLogger(__name__)


class ExportError(Exception):
    """Raised when export tooling fails or is missing."""


# GitHub-flavoured Markdown is what the editor previews, so lists and headings that follow a
# line directly are lists and headings in the export too. Dollar signs are money, not math.
MARKDOWN_FORMAT = "gfm+smart-tex_math_dollars-yaml_metadata_block"


def style_template(owner) -> tuple[Path, dict[str, str]]:
    """The owner's uploaded template and look choices, or the built-in default."""
    try:
        template = owner.export_style_template
    except ExportStyleTemplate.DoesNotExist:
        return DEFAULT_REFERENCE, {}
    path = Path(template.file.path)
    if path.is_file():
        return path, template.style_map
    logger.warning("Style template %s is missing from storage; using the default", template.pk)
    return DEFAULT_REFERENCE, {}


def _run_pandoc(pandoc: str, *arguments: str, stdin: bytes) -> bytes:
    try:
        result = subprocess.run(
            [pandoc, *arguments], input=stdin, check=True, capture_output=True, timeout=120
        )
    except subprocess.CalledProcessError as exc:
        logger.error("pandoc failed: %s", exc.stderr.decode(errors="replace"))
        raise ExportError("Could not convert the document to Word.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExportError("Word export timed out.") from exc
    return result.stdout


def export_markdown_to_docx(markdown: str, *, owner) -> bytes:
    pandoc = shutil.which("pandoc")
    if not pandoc:
        raise ExportError("pandoc is not installed on this server.")
    reference, style_map = style_template(owner)
    if not reference.is_file():
        raise ExportError("The export reference document is missing.")

    tree = json.loads(
        _run_pandoc(pandoc, "-f", MARKDOWN_FORMAT, "-t", "json", stdin=markdown.encode())
    )
    try:
        with open_prepared_reference(reference, style_map) as prepared:
            tree = structure_document(tree, header_rule=prepared.header_rule)
            docx = _run_pandoc(
                pandoc,
                *("-f", "json", "-t", "docx", "-o", "-"),
                f"--reference-doc={prepared.path}",
                stdin=json.dumps(tree).encode(),
            )
    except TemplateError as exc:
        logger.error("Style template of user %s is unusable: %s", owner.pk, exc)
        raise ExportError(f"The export style template cannot be used. {exc}") from exc
    return indent_lists(docx)


def docx_bytes_to_pdf(docx: bytes) -> bytes:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise ExportError("LibreOffice is not installed on this server.")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        docx_path = tmp_path / "document.docx"
        docx_path.write_bytes(docx)
        profile = tmp_path / "lo-profile"
        profile.mkdir()
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            f"-env:UserInstallation=file://{profile.resolve()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(tmp_path),
            str(docx_path),
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=180)
        except subprocess.CalledProcessError as exc:
            logger.error("LibreOffice failed: %s", exc.stderr.decode(errors="replace"))
            raise ExportError("Could not convert the document to PDF.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ExportError("PDF export timed out.") from exc
        pdf_path = tmp_path / "document.pdf"
        if not pdf_path.is_file():
            raise ExportError("PDF export produced no file.")
        return pdf_path.read_bytes()


def export_markdown(markdown: str, *, owner) -> tuple[bytes, bytes]:
    docx = export_markdown_to_docx(markdown, owner=owner)
    pdf = docx_bytes_to_pdf(docx)
    return docx, pdf
