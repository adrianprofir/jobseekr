"""Export Markdown authored documents to DOCX (pandoc) and PDF (LibreOffice)."""

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings

from .models import ExportStyleTemplate

logger = logging.getLogger(__name__)

DEFAULT_REFERENCE = Path(__file__).resolve().parent / "data" / "default-reference.docx"


class ExportError(Exception):
    """Raised when export tooling fails or is missing."""


def reference_doc_path(owner):
    try:
        template = owner.export_style_template
    except ExportStyleTemplate.DoesNotExist:
        return DEFAULT_REFERENCE
    path = Path(template.file.path)
    if path.is_file():
        return path
    return DEFAULT_REFERENCE


def export_markdown_to_docx(markdown: str, *, owner) -> bytes:
    pandoc = shutil.which("pandoc")
    if not pandoc:
        raise ExportError("pandoc is not installed on this server.")
    reference = reference_doc_path(owner)
    if not reference.is_file():
        raise ExportError("The export reference document is missing.")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        md_path = tmp_path / "document.md"
        out_path = tmp_path / "document.docx"
        md_path.write_text(markdown, encoding="utf-8")
        cmd = [
            pandoc,
            str(md_path),
            "-f",
            "markdown",
            "-t",
            "docx",
            "-o",
            str(out_path),
            f"--reference-doc={reference}",
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        except subprocess.CalledProcessError as exc:
            logger.error("pandoc failed: %s", exc.stderr.decode(errors="replace"))
            raise ExportError("Could not convert the document to Word.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ExportError("Word export timed out.") from exc
        return out_path.read_bytes()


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
