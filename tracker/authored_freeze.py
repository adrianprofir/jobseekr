"""Freeze tailored authored documents as the exact files sent with an application."""

import logging
from pathlib import Path

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .authored_export import ExportError, export_markdown
from .forms import create_document
from .models import Application, AuthoredDocument, Document, Status

logger = logging.getLogger(__name__)


@transaction.atomic
def freeze_authored_document(authored: AuthoredDocument) -> AuthoredDocument:
    """Export, store immutable files and link CV/cover letter on the application."""
    if authored.is_frozen:
        return authored
    if authored.is_base:
        raise ValueError("Only tailored documents can be marked sent.")
    application = authored.application
    body = authored.body
    try:
        docx_bytes, pdf_bytes = export_markdown(body, owner=authored.owner)
    except ExportError:
        raise

    stem = _safe_stem(authored.name)
    docx_name = f"{stem}.docx"
    pdf_name = f"{stem}.pdf"

    authored.frozen_body = body
    authored.frozen_at = timezone.now()
    authored.frozen_docx.save(docx_name, ContentFile(docx_bytes), save=False)
    authored.frozen_pdf.save(pdf_name, ContentFile(pdf_bytes), save=False)

    sent = _sent_document_for_kind(authored, application, docx_bytes, docx_name)
    if sent:
        authored.sent_document = sent
    authored.save()

    if sent:
        _attach_to_application(application, authored.kind, sent)

    return authored


def _safe_stem(name: str) -> str:
    stem = Path(name).stem or "document"
    return stem[:180]


def _sent_document_for_kind(
    authored: AuthoredDocument, application: Application, docx_bytes: bytes, filename: str
) -> Document | None:
    kind_map = {
        AuthoredDocument.Kind.CV: Document.Kind.CV,
        AuthoredDocument.Kind.COVER_LETTER: Document.Kind.COVER_LETTER,
    }
    doc_kind = kind_map.get(authored.kind)
    if not doc_kind:
        return None
    upload = ContentFile(docx_bytes, name=filename)
    return create_document(application.owner, doc_kind, upload, label=authored.name)


def _attach_to_application(application: Application, kind: str, document: Document) -> None:
    update_fields = ["updated_at"]
    if kind == AuthoredDocument.Kind.CV and application.cv_id != document.pk:
        application.cv = document
        update_fields.append("cv")
    elif kind == AuthoredDocument.Kind.COVER_LETTER and application.cover_letter_id != document.pk:
        application.cover_letter = document
        update_fields.append("cover_letter")
    application.save(update_fields=update_fields)


def freeze_application_authored_on_applied(application: Application) -> None:
    """When an application leaves wishlist, freeze any unfrozen tailored documents."""
    if application.status == Status.WISHLIST:
        return
    for authored in application.authored_documents.filter(frozen_at__isnull=True):
        try:
            freeze_authored_document(authored)
        except ExportError as exc:
            logger.warning(
                "Could not auto-freeze authored document %s for application %s: %s",
                authored.pk,
                application.pk,
                exc,
            )
