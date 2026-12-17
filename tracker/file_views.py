"""The Files section of an application: upload, attach from the library, remove.

Every action works as a plain form post that comes back to the page. The page's
script (static/js/application-files.js) asks for JSON instead and swaps in the
re-rendered parts, so nothing reloads.
"""

import logging

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from .forms import ApplicationFilesForm, AttachDocumentsForm
from .models import Application, Document

logger = logging.getLogger(__name__)


def files_context(application):
    """What the Files section shows: the attached files and the rest of the library."""
    files = application.files()
    attached = [document.pk for document in files]
    library = Document.objects.filter(owner=application.owner_id).exclude(pk__in=attached)
    order = list(Document.Kind)
    return {
        # Each with whether it is the CV or cover letter recorded as sent.
        "files": [(d, d in (application.cv, application.cover_letter)) for d in files],
        "library": sorted(library, key=lambda document: order.index(document.kind)),
        "upload_form": ApplicationFilesForm(),
        "max_upload_mb": settings.DOCUMENT_MAX_UPLOAD_MB,
    }


def _application(request, pk):
    return get_object_or_404(Application.objects.filter(owner=request.user), pk=pk)


def _wants_json(request):
    return request.headers.get("X-Requested-With") == "fetch"


def _done(request, application, message, **extra):
    if not _wants_json(request):
        messages.success(request, message)
        return redirect(f"{application.get_absolute_url()}#files")
    context = {
        "application": application,
        "events": application.events.all(),
        **files_context(application),
    }
    parts = {
        "list": "tracker/includes/file_list.html",
        "picker": "tracker/includes/file_picker.html",
        "history": "tracker/includes/timeline.html",
    }
    html = {name: render_to_string(path, context, request) for name, path in parts.items()}
    return JsonResponse(
        {"ok": True, "message": message, "count": len(context["files"]), "html": html, **extra}
    )


def _refused(request, application, message, status=400):
    if not _wants_json(request):
        messages.error(request, message)
        return redirect(f"{application.get_absolute_url()}#files")
    return JsonResponse({"ok": False, "error": message}, status=status)


def _names(documents):
    return documents[0].label if len(documents) == 1 else f"{len(documents)} files"


def reused_note(document, attached=True):
    """What to say about an upload that was in the library already."""
    name = f'"{document.label}" ({document.get_kind_display()})'
    if attached:
        return f"Already in your documents as {name} - attached it."
    return f"Already attached to this application as {name}."


@require_POST
@transaction.atomic
def application_files_upload(request, pk):
    # Locked, so the same file sent twice at once still becomes one document.
    application = get_object_or_404(
        Application.objects.filter(owner=request.user).select_for_update(), pk=pk
    )
    if not settings.DOCUMENT_UPLOADS_ENABLED:
        return _refused(request, application, "Uploads are switched off.", status=403)
    form = ApplicationFilesForm(request.POST, request.FILES)
    if not form.is_valid():
        errors = [error for field_errors in form.errors.values() for error in field_errors]
        return _refused(request, application, " ".join(errors))
    saved = form.save(application)
    added = application.attach_files([document for document, _ in saved])
    new = [document for document, created in saved if created]
    # Once each, also when one file was chosen twice.
    reused = list(dict.fromkeys(d for d, created in saved if not created and d not in new))
    logger.info(
        "Application %s files uploaded: %s new, %s already in the library",
        application.pk,
        [document.pk for document in new],
        [document.pk for document in reused],
    )
    notes = [reused_note(document, attached=document in added) for document in reused]
    summary = [f"Attached {_names(new)}."] if new else []
    return _done(request, application, " ".join(summary + notes), reused=bool(notes))


@require_POST
@transaction.atomic
def application_files_attach(request, pk):
    application = _application(request, pk)
    form = AttachDocumentsForm(request.POST, owner=request.user)
    if not form.is_valid():
        return _refused(request, application, " ".join(form.errors["document"]))
    documents = list(form.cleaned_data["document"])
    added = application.attach_files(documents)
    logger.info("Application %s files attached: %s", application.pk, [d.pk for d in added])
    return _done(request, application, f"Attached {_names(documents)}.")


@require_POST
def application_file_remove(request, pk, document_pk):
    application = _application(request, pk)
    document = get_object_or_404(Document.objects.filter(owner=request.user), pk=document_pk)
    if not application.detach_file(document):
        raise Http404("This document is not attached to the application.")
    logger.info("Application %s file removed: %s", application.pk, document.pk)
    return _done(
        request,
        application,
        f"Removed {document.label}. It is still in your documents.",
        removed=document.pk,
    )


@require_POST
def application_file_sent(request, pk, document_pk):
    application = _application(request, pk)
    document = get_object_or_404(
        Document.objects.filter(owner=request.user, attachments__application=application),
        pk=document_pk,
    )
    try:
        application.record_sent(document)
    except ValidationError as error:
        return _refused(request, application, error.message)
    logger.info("Application %s recorded document %s as sent", application.pk, document.pk)
    return _done(request, application, f"{document.label} is now the {document.kind_in_text} sent.")
