import json
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .authored_export import ExportError, export_markdown, export_markdown_to_docx
from .authored_export_cache import remember_export
from .authored_forms import (
    AuthoredDocumentForm,
    CopyFromBaseForm,
    ExportStyleTemplateForm,
    MarkSentForm,
    StyleMapForm,
)
from .authored_freeze import (
    FreezeError,
    existing_application_attachment,
    freeze_authored_document,
)
from .authored_limits import assert_demo_may_copy
from .authored_styles import TemplateError, read_template
from .models import Application, AuthoredDocument, ExportStyleTemplate

SAMPLE_CV = Path(__file__).resolve().parent / "data" / "sample-cv.md"


def _base_queryset(user):
    return AuthoredDocument.objects.filter(owner=user, application__isnull=True)


def _application_authored(user, application_pk):
    application = get_object_or_404(Application.objects.filter(owner=user), pk=application_pk)
    return application


def authored_hub(request):
    """Base written documents and export style settings."""
    bases = _base_queryset(request.user).order_by("kind", "name")
    sections = []
    for kind in AuthoredDocument.Kind:
        items = [d for d in bases if d.kind == kind.value]
        sections.append((kind.value, kind.label, items))
    return render(
        request,
        "tracker/authored_list.html",
        {
            "sections": sections,
            "style_template": _style_template(request.user),
            "uploads_enabled": settings.DOCUMENT_UPLOADS_ENABLED,
        },
    )


@require_http_methods(["GET", "POST"])
def authored_create(request):
    form = AuthoredDocumentForm(request.POST or None, owner=request.user, is_base=True)
    if request.method == "POST" and form.is_valid():
        document = form.save()
        messages.success(request, f"Created {document.name}.")
        return redirect("authored-edit", pk=document.pk)
    return render(
        request,
        "tracker/authored_form.html",
        {"form": form, "title": "New written document", "is_base": True},
    )


@require_http_methods(["GET", "POST"])
def authored_edit(request, pk):
    document = get_object_or_404(_base_queryset(request.user), pk=pk)
    if document.is_frozen:
        messages.info(request, "This document is frozen and cannot be edited.")
        return redirect("authored-hub")
    if request.method == "POST" and request.headers.get("X-Requested-With") == "save":
        return _save_json(request, document)
    form = AuthoredDocumentForm(
        request.POST or None, instance=document, owner=request.user, is_base=True
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saved.")
        return redirect("authored-edit", pk=document.pk)
    return render(
        request,
        "tracker/authored_editor.html",
        {
            "document": document,
            "form": form,
            "is_base": True,
            "autosave_url": request.path,
            "diff_base": None,
        },
    )


@require_http_methods(["GET", "POST"])
def authored_delete(request, pk):
    document = get_object_or_404(_base_queryset(request.user), pk=pk)
    if document.copies.exists():
        messages.error(request, "Delete tailored copies on applications first.")
        return redirect("authored-hub")
    if request.method == "POST":
        label = document.name
        document.delete()
        messages.success(request, f"Deleted {label}.")
        return redirect("authored-hub")
    return render(request, "tracker/authored_confirm_delete.html", {"document": document})


def authored_diff(request, pk):
    document = get_object_or_404(AuthoredDocument.objects.filter(owner=request.user), pk=pk)
    if document.is_base:
        messages.info(request, "Diff is for tailored copies against their base.")
        return redirect("authored-edit", pk=document.pk)
    base = document.source_base
    if not base:
        messages.error(request, "This copy has no base document to compare with.")
        return redirect(document)
    base_changed = document.base_changed_since_copy()
    return render(
        request,
        "tracker/authored_diff.html",
        {
            "document": document,
            "base": base,
            "base_changed": base_changed,
            "left_label": base.name,
            "right_label": document.name,
            "left_text": base.body,
            "right_text": document.body,
        },
    )


def _export_response(request, document, fmt: str):
    owner = request.user
    body = document.editable_body
    stem = document.name.replace("/", "-")
    try:
        if fmt == "docx":
            content = export_markdown_to_docx(body, owner=owner)
            filename = f"{stem}.docx"
            content_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        elif fmt == "pdf":
            docx, pdf = export_markdown(body, owner=owner)
            content = pdf
            filename = f"{stem}.pdf"
            content_type = "application/pdf"
        else:
            raise Http404
    except ExportError as exc:
        messages.error(request, str(exc))
        return redirect(document)
    remember_export(document, fmt, content)
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response


@require_GET
def authored_export(request, pk, fmt):
    document = get_object_or_404(AuthoredDocument.objects.filter(owner=request.user), pk=pk)
    if document.is_frozen:
        if fmt != document.sent_format:
            raise Http404("This document was sent in a different format.")
        if fmt == AuthoredDocument.SentFormat.DOCX and document.frozen_docx:
            return _frozen_file(document.frozen_docx, "docx")
        if fmt == AuthoredDocument.SentFormat.PDF and document.frozen_pdf:
            return _frozen_file(document.frozen_pdf, "pdf")
        raise Http404("The exported file is missing from storage.")
    return _export_response(request, document, fmt)


def _frozen_file(field, kind):
    try:
        handle = field.open("rb")
    except FileNotFoundError:
        raise Http404("The exported file is missing from storage.") from None
    name = field.name.rsplit("/", 1)[-1]
    content_type = (
        "application/pdf"
        if kind == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    response = FileResponse(handle, as_attachment=True, filename=name, content_type=content_type)
    response["Cache-Control"] = "private, no-store"
    return response


@require_http_methods(["GET", "POST"])
def authored_style_template(request):
    if not settings.DOCUMENT_UPLOADS_ENABLED:
        return render(request, "tracker/authored_style_disabled.html")
    existing = _style_template(request.user)
    form = ExportStyleTemplateForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        old_path = existing.file.name if existing and existing.file.name else None
        template, _created = ExportStyleTemplate.objects.update_or_create(
            owner=request.user,
            defaults={
                "file": upload,
                "original_filename": upload.name,
                "style_map": {},
                "uploaded_at": timezone.now(),
            },
        )
        if old_path and old_path != template.file.name:
            storage = template.file.storage

            def drop_old():
                storage.delete(old_path)

            transaction.on_commit(drop_old)
        messages.success(request, "Style template saved. Check below how its styles are used.")
        return redirect("authored-style")
    return _render_style_page(request, existing, form=form)


@require_POST
def authored_style_map(request):
    """Save which look of the template each part of a document gets."""
    existing = _style_template(request.user)
    if not settings.DOCUMENT_UPLOADS_ENABLED or existing is None:
        raise Http404("There is no style template to adjust.")
    if "reset" in request.POST:
        existing.style_map = {}
        existing.save(update_fields=["style_map"])
        messages.success(request, "Back to the automatic choice.")
        return redirect("authored-style")
    looks, _error = _read_looks(existing)
    if looks is None:
        return redirect("authored-style")
    form = StyleMapForm(request.POST, template=looks, style_map=existing.style_map)
    if not form.is_valid():
        return _render_style_page(request, existing, map_form=form)
    existing.style_map = form.cleaned_data
    existing.save(update_fields=["style_map"])
    messages.success(request, "Style choices saved.")
    return redirect("authored-style")


@require_GET
def authored_style_preview(request):
    """A fictional CV as PDF in the current export style."""
    try:
        _docx, pdf = export_markdown(SAMPLE_CV.read_text(encoding="utf-8"), owner=request.user)
    except ExportError as exc:
        messages.error(request, str(exc))
        return redirect("authored-style")
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = 'inline; filename="style-preview.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response


def _style_template(user) -> ExportStyleTemplate | None:
    return ExportStyleTemplate.objects.filter(owner=user).first()


def _read_looks(existing):
    """The looks in the stored template, or the reason it cannot be read."""
    try:
        with existing.file.open("rb") as handle:
            return read_template(handle), ""
    except TemplateError as exc:
        return None, str(exc)
    except FileNotFoundError:
        return None, "The file is missing from storage. Upload it again."


def _render_style_page(request, existing, *, form=None, map_form=None):
    template_error = ""
    if existing and map_form is None:
        looks, template_error = _read_looks(existing)
        if looks and looks.looks:
            map_form = StyleMapForm(template=looks, style_map=existing.style_map)
    return render(
        request,
        "tracker/authored_style.html",
        {
            "form": form or ExportStyleTemplateForm(),
            "map_form": map_form,
            "existing": existing,
            "template_error": template_error,
        },
    )


def application_authored_list(request, application_pk):
    application = _application_authored(request.user, application_pk)
    documents = application.authored_documents.select_related("source_base")
    bases = _base_queryset(request.user)
    copy_form = CopyFromBaseForm(owner=request.user, application=application)
    return render(
        request,
        "tracker/application_authored_list.html",
        {
            "application": application,
            "documents": documents,
            "bases": bases,
            "copy_form": copy_form,
        },
    )


@require_POST
@transaction.atomic
def application_authored_copy(request, application_pk):
    application = _application_authored(request.user, application_pk)
    assert_demo_may_copy(request.user, application)
    form = CopyFromBaseForm(request.POST, owner=request.user, application=application)
    if not form.is_valid():
        messages.error(request, "Pick a base document.")
        return redirect("application-authored-list", application_pk=application.pk)
    base = form.cleaned_data["base"]
    copy = AuthoredDocument.objects.create(
        owner=request.user,
        application=application,
        source_base=base,
        kind=base.kind,
        name=f"{base.name} · {application.role_title}",
        body=base.body,
        copied_at=timezone.now(),
    )
    messages.success(request, f"Copied {base.name} for this application.")
    return redirect("authored-application-edit", application_pk=application.pk, pk=copy.pk)


@require_http_methods(["GET", "POST"])
def authored_application_edit(request, application_pk, pk):
    application = _application_authored(request.user, application_pk)
    document = get_object_or_404(
        application.authored_documents.select_related("source_base"), pk=pk
    )
    if document.is_frozen:
        return render(
            request,
            "tracker/authored_editor.html",
            {
                "document": document,
                "form": None,
                "is_base": False,
                "application": application,
                "frozen": True,
            },
        )
    if request.method == "POST" and request.headers.get("X-Requested-With") == "save":
        return _save_json(request, document)
    form = AuthoredDocumentForm(
        request.POST or None,
        instance=document,
        owner=request.user,
        is_base=False,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saved.")
        return redirect("authored-application-edit", application_pk=application.pk, pk=document.pk)
    base = document.source_base
    return render(
        request,
        "tracker/authored_editor.html",
        {
            "document": document,
            "form": form,
            "is_base": False,
            "application": application,
            "autosave_url": request.path,
            "diff_base": base,
            "base_changed": document.base_changed_since_copy(),
        },
    )


@require_http_methods(["GET", "POST"])
@transaction.atomic
def authored_mark_sent(request, application_pk, pk):
    application = _application_authored(request.user, application_pk)
    document = get_object_or_404(application.authored_documents.select_for_update(), pk=pk)
    if document.is_frozen:
        messages.info(request, "This document is already marked sent.")
        return redirect("application-detail", pk=application.pk)

    existing = existing_application_attachment(application, document.kind)
    form = MarkSentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        replace = form.cleaned_data["replace_attachment"]
        attach = False if existing and not replace else existing is None or replace
        try:
            freeze_authored_document(
                document,
                fmt=form.cleaned_data["fmt"],
                attach_to_application=attach,
            )
        except FreezeError as exc:
            messages.error(request, str(exc))
            return redirect(
                "authored-application-edit",
                application_pk=application.pk,
                pk=document.pk,
            )
        messages.success(request, f"Marked {document.name} as sent.")
        if existing and not attach:
            messages.info(
                request,
                "The frozen file is saved on this document; the application's existing "
                "attachment was left unchanged.",
            )
        return redirect("application-detail", pk=application.pk)

    if request.method == "POST":
        messages.error(request, "Pick the format you sent.")
    return render(
        request,
        "tracker/authored_mark_sent.html",
        {
            "application": application,
            "document": document,
            "form": form if form.is_bound else MarkSentForm(),
            "existing_attachment": existing,
        },
    )


@require_http_methods(["GET", "POST"])
def authored_application_delete(request, application_pk, pk):
    application = _application_authored(request.user, application_pk)
    document = get_object_or_404(application.authored_documents, pk=pk)
    if document.is_frozen:
        messages.error(request, "Sent documents cannot be deleted.")
        return redirect("application-detail", pk=application.pk)
    if request.method == "POST":
        document.delete()
        messages.success(request, "Deleted the tailored document.")
        return redirect("application-authored-list", application_pk=application.pk)
    return render(
        request,
        "tracker/authored_application_confirm_delete.html",
        {"application": application, "document": document},
    )


def _save_json(request, document):
    if document.is_frozen:
        return JsonResponse({"ok": False, "error": "frozen"}, status=403)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except json.JSONDecodeError, UnicodeDecodeError:
        return JsonResponse({"ok": False, "error": "invalid"}, status=400)
    if "body" not in payload:
        return JsonResponse({"ok": False, "error": "invalid"}, status=400)
    body = payload.get("body")
    if body is None or not isinstance(body, str):
        return JsonResponse({"ok": False, "error": "invalid"}, status=400)
    name = payload.get("name")
    client_revision = payload.get("revision")
    if client_revision:
        document.refresh_from_db(fields=["updated_at"])
        if document.updated_at.isoformat() != client_revision:
            return JsonResponse({"ok": False, "error": "stale"}, status=409)
    if settings.DEMO_MODE and len(body) > settings.SANDBOX_MAX_AUTHORED_BODY_CHARS:
        return JsonResponse({"ok": False, "error": "too_long"}, status=400)
    if name is not None:
        document.name = str(name)[:200]
    document.body = body
    document.save(update_fields=["name", "body", "updated_at"])
    return JsonResponse(
        {
            "ok": True,
            "saved_at": timezone.now().isoformat(),
            "revision": document.updated_at.isoformat(),
        }
    )
