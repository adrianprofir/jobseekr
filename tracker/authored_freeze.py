"""Freeze tailored authored documents as the exact file the user marked sent."""

from pathlib import Path

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .authored_export import ExportError, export_markdown, export_markdown_to_docx
from .authored_export_cache import recall_export, remember_export
from .authored_limits import assert_demo_may_export
from .forms import create_document
from .models import Application, AuthoredDocument, Document


class FreezeError(Exception):
    """User-visible failure while marking a document sent."""


@transaction.atomic
def freeze_authored_document(
    authored: AuthoredDocument,
    *,
    fmt: str,
    attach_to_application: bool,
) -> AuthoredDocument:
    if authored.is_frozen:
        return authored
    if authored.is_base:
        raise FreezeError("Only tailored documents can be marked sent.")
    if fmt not in (AuthoredDocument.SentFormat.DOCX, AuthoredDocument.SentFormat.PDF):
        raise FreezeError("Pick Word or PDF.")

    application = authored.application
    body = authored.body
    assert_demo_may_export(authored.owner)

    filename = (
        f"{_safe_stem(authored.name)}.docx"
        if fmt == AuthoredDocument.SentFormat.DOCX
        else f"{_safe_stem(authored.name)}.pdf"
    )
    content = recall_export(authored, fmt)
    try:
        if content is None:
            if fmt == AuthoredDocument.SentFormat.DOCX:
                content = export_markdown_to_docx(body, owner=authored.owner)
            else:
                _docx, content = export_markdown(body, owner=authored.owner)
            remember_export(authored, fmt, content)
    except ExportError as exc:
        raise FreezeError(str(exc)) from exc

    authored.frozen_body = body
    authored.frozen_at = timezone.now()
    authored.sent_format = fmt
    if fmt == AuthoredDocument.SentFormat.DOCX:
        authored.frozen_docx.save(filename, ContentFile(content), save=False)
    else:
        authored.frozen_pdf.save(filename, ContentFile(content), save=False)

    sent = _library_document_for_bytes(authored, content, filename)
    authored.sent_document = sent
    authored.save()

    if attach_to_application and sent:
        _attach_to_application(application, authored.kind, sent)

    return authored


def _safe_stem(name: str) -> str:
    stem = Path(name).stem or "document"
    return stem[:180]


def _library_document_for_bytes(
    authored: AuthoredDocument, content: bytes, filename: str
) -> Document | None:
    kind_map = {
        AuthoredDocument.Kind.CV: Document.Kind.CV,
        AuthoredDocument.Kind.COVER_LETTER: Document.Kind.COVER_LETTER,
    }
    doc_kind = kind_map.get(authored.kind)
    if not doc_kind:
        return None
    upload = ContentFile(content, name=filename)
    return create_document(authored.owner, doc_kind, upload, label=authored.name)


def _attach_to_application(application: Application, kind: str, document: Document) -> None:
    update_fields = ["updated_at"]
    if kind == AuthoredDocument.Kind.CV:
        application.cv = document
        update_fields.append("cv")
    elif kind == AuthoredDocument.Kind.COVER_LETTER:
        application.cover_letter = document
        update_fields.append("cover_letter")
    application.save(update_fields=update_fields)


def existing_application_attachment(
    application: Application, authored_kind: str
) -> Document | None:
    if authored_kind == AuthoredDocument.Kind.CV:
        return application.cv
    if authored_kind == AuthoredDocument.Kind.COVER_LETTER:
        return application.cover_letter
    return None
