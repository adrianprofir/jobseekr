import logging
from dataclasses import dataclass, field
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Case, Count, F, IntegerField, Q, Value, When
from django.db.models.deletion import RestrictedError
from django.db.models.functions import Lower
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .capture import Contact, board_name, capture_posting, find_contact
from .capture.samples import find_sample
from .duplicates import find_duplicates
from .file_views import files_context, reused_note
from .forms import (
    ApplicationForm,
    CompanyForm,
    DocumentForm,
    NoteForm,
    SnoozeForm,
    StatusForm,
)
from .models import CLOSED_STATUSES, Application, ApplicationEvent, Company, Document, Status
from .posting_body import paste_html_to_markdown
from .reminders import due_reminders, upcoming_reminders
from .summary import build_weekly_summary, parse_week, week_start

logger = logging.getLogger(__name__)

STATUS_ORDER = Case(
    *[When(status=value, then=Value(i)) for i, value in enumerate(Status.values)],
    output_field=IntegerField(),
)

SORT_OPTIONS = {
    "-date_applied": ("Newest applied", [F("date_applied").desc(nulls_last=True), "-created_at"]),
    "date_applied": ("Oldest applied", [F("date_applied").asc(nulls_last=True), "created_at"]),
    "-updated_at": ("Recently updated", ["-updated_at"]),
    "next_follow_up": (
        "Follow-up soonest",
        [F("next_follow_up").asc(nulls_last=True), F("date_applied").desc(nulls_last=True)],
    ),
    "company": ("Company A-Z", ["company__name", "role_title"]),
    "status": ("Pipeline stage", ["status_order", F("date_applied").desc(nulls_last=True)]),
}
DEFAULT_SORT = "-date_applied"


@login_not_required
@require_GET
def healthz(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok", content_type="text/plain")


def application_list(request):
    status = request.GET.get("status", "")
    query = request.GET.get("q", "").strip()
    sort = request.GET.get("sort", DEFAULT_SORT)
    if sort not in SORT_OPTIONS:
        sort = DEFAULT_SORT

    owned = Application.objects.filter(owner=request.user)
    applications = owned.select_related("company", "cv", "cover_letter").annotate(
        status_order=STATUS_ORDER
    )
    if query:
        applications = applications.filter(
            Q(company__name__icontains=query)
            | Q(role_title__icontains=query)
            | Q(location__icontains=query)
            | Q(contact_name__icontains=query)
            | Q(source__icontains=query)
            | Q(notes__icontains=query)
            | Q(posting_text__icontains=query)
        )
    status_counts = dict(
        applications.order_by()
        .values_list("status")
        .annotate(n=Count("pk"))
        .values_list("status", "n")
    )
    if status == "open":
        applications = applications.open()
    elif status in Status.values:
        applications = applications.filter(status=status)
    else:
        status = ""
    applications = applications.order_by(*SORT_OPTIONS[sort][1]).prefetch_related("attachments")

    total = sum(status_counts.values())
    closed = sum(status_counts.get(s, 0) for s in CLOSED_STATUSES)
    status_filters = [
        ("", "All", total),
        ("open", "Open", total - closed),
        *[(value, label, status_counts.get(value, 0)) for value, label in Status.choices],
    ]
    return render(
        request,
        "tracker/application_list.html",
        {
            "applications": applications,
            "attention": due_reminders(request.user),
            "status": status,
            "status_filters": status_filters,
            "query": query,
            "sort": sort,
            "sort_options": [(key, label) for key, (label, _) in SORT_OPTIONS.items()],
            "has_any": owned.exists(),
            "stale_after_days": settings.STALE_AFTER_DAYS,
            "snooze_form": SnoozeForm(),
        },
    )


def can_fetch(url):
    """Whether capture can read this link: any link when live, only the samples otherwise."""
    if settings.CAPTURE_MODE == "samples":
        return find_sample(url) is not None
    return bool(url)


def application_detail(request, pk):
    application = get_object_or_404(
        Application.objects.filter(owner=request.user)
        .select_related("company", "cv", "cover_letter")
        .prefetch_related("authored_documents"),
        pk=pk,
    )
    return render(
        request,
        "tracker/application_detail.html",
        {
            "application": application,
            "can_fetch_posting": can_fetch(application.posting_url),
            "events": application.events.all(),
            **files_context(application),
            "status_form": StatusForm(initial={"status": application.status}),
            "note_form": NoteForm(),
        },
    )


def _form_context(form, **extra):
    owner = form.owner
    return {
        "form": form,
        "companies": Company.objects.filter(owner=owner).values_list("name", flat=True),
        "sources": sorted(
            set(settings.SOURCE_SUGGESTIONS)
            | set(
                Application.objects.filter(owner=owner)
                .exclude(source="")
                .values_list("source", flat=True)
                .distinct()
            )
        ),
        **extra,
    }


def _changed_labels(form):
    """Human-readable names of the fields an edit changed, for the history."""
    ignore = {"status"}
    if form.cleaned_data.get("status") in CLOSED_STATUSES:
        ignore.add("next_follow_up")
    labels = []
    for name in form.changed_data:
        if name in ignore:
            continue
        label = str(form.fields[name].label)
        label = label[0].lower() + label[1:]
        if label not in labels:
            labels.append(label)
    return labels


# Form fields a captured posting can fill, with the names used in messages.
CAPTURED_FIELDS = {
    "role_title": "role",
    "company_name": "company",
    "location": "location",
    "work_mode": "work mode",
    "salary": "salary",
    "contact_name": "contact person",
    "contact_email": "contact email",
    "contact_phone": "contact phone",
    "contact_other": "how to reach",
    "source": "source",
    "posting_markdown": "a copy of the ad",
}
FILE_FIELDS = {"new_cv", "new_cover_letter"}
# The form's buttons that fill fields in instead of saving.
CAPTURE_BUTTONS = {"fetch", "read_ad"}


@dataclass
class Capture:
    """What fetching a posting found, for the notice above the form."""

    url: str
    filled: list = field(default_factory=list)
    error: str = ""
    duplicates: list = field(default_factory=list)
    files_dropped: bool = False
    # True when only the pasted ad was read, not a link.
    pasted: bool = False


def _captured_values(owner, posting):
    company = posting.company
    companies = Company.objects.filter(owner=owner)
    if company and (existing := companies.filter(name__iexact=company).first()):
        company = existing.name
    return {
        "role_title": posting.role_title,
        "company_name": company,
        "location": posting.location,
        "work_mode": posting.work_mode,
        "salary": posting.salary,
        "source": posting.source,
        "posting_markdown": posting.description_md or posting.description,
    }


def _contact_values(current, *contacts):
    """The contact fields to fill from what was found, the most trusted source first.

    Nothing is filled when the form already holds another person's details.
    """
    typed = {key: current[f"contact_{key}"].value() or "" for key in ("name", "email", "phone")}
    found = Contact()
    for contact in contacts:
        if not contact.conflicts_with(**typed):
            found = found.completed_by(contact)
    return {
        "contact_name": found.name,
        "contact_email": found.email,
        "contact_phone": found.phone,
        "contact_other": found.other,
    }


def _fill_blanks(initial, current, values, *, replace=()):
    """Put captured values into the empty fields; the names of those filled."""
    filled = []
    for name, value in values.items():
        if value and (name in replace or not current[name].value()):
            initial[name] = value
            filled.append(CAPTURED_FIELDS[name])
    return filled


def _read_pasted_ad(owner, initial, instance=None):
    """Fill the blank contact fields from the ad text in the form, without a link."""
    current = ApplicationForm(initial=initial, instance=instance, owner=owner)
    capture = Capture(url="", pasted=True)
    ad = current["posting_markdown"].value() or ""
    if not ad.strip():
        capture.error = 'Paste the ad into "Copy of the job ad" first.'
        return current, capture
    contact = find_contact(ad, current["company_name"].value() or "")
    values = _contact_values(current, contact)
    capture.filled = _fill_blanks(initial, current, values)
    if not contact:
        capture.error = "The ad names no contact person or way to reach one."
    return ApplicationForm(initial=initial, instance=instance, owner=owner), capture


def _capture_form(owner, url, initial=None, instance=None, *, refresh_posting=False):
    """An unsaved form with the blank fields filled in from the posting at `url`.

    Nothing is saved: the user reviews the values and submits the form.
    """
    initial = dict(initial or {})
    try:
        url = forms.URLField(assume_scheme="https").clean(url)
    except ValidationError:
        capture = Capture(url=url, error="Enter a valid web address to fetch.")
        return ApplicationForm(initial=initial, instance=instance, owner=owner), capture

    result = capture_posting(url)
    capture = Capture(url=result.url, error=result.error)
    initial["posting_url"] = result.url
    current = ApplicationForm(initial=initial, instance=instance, owner=owner)
    # An ad already pasted into the form can name the contact when the page does not.
    pasted = current["posting_markdown"].value() or ""
    contacts = [find_contact(pasted, current["company_name"].value() or "")]
    if result.posting:
        contacts.insert(0, result.posting.contact)
        values = _captured_values(owner, result.posting)
        values |= _contact_values(current, *contacts)
        replace = ("posting_markdown",) if refresh_posting else ()
        capture.filled = _fill_blanks(initial, current, values, replace=replace)
    else:
        capture.filled = _fill_blanks(initial, current, _contact_values(current, *contacts))
        if (source := board_name(result.url)) and not current["source"].value():
            # The board is known from the link even when it would not show the page.
            initial["source"] = source
    form = ApplicationForm(initial=initial, instance=instance, owner=owner)
    capture.duplicates = find_duplicates(
        owner,
        url=result.url,
        company=form["company_name"].value() or "",
        role=form["role_title"].value() or "",
        exclude_pk=instance and instance.pk,
    )
    return form, capture


def _capture_from_post(request, instance=None):
    """Handle the form's fetch buttons: keep what was typed, fill the gaps."""
    typed = {
        name: request.POST.get(name)
        for name in ApplicationForm.base_fields
        if name not in FILE_FIELDS and name in request.POST
    }
    # Show a rich paste as the Markdown it will be saved as, so it can be read and edited.
    paste = typed.pop("posting_paste_html", "").strip()
    if paste and (converted := paste_html_to_markdown(paste)):
        typed["posting_markdown"] = converted
    url = typed.get("posting_url", "").strip()
    ad_only = "read_ad" in request.POST or (not url and typed.get("posting_markdown", "").strip())
    if ad_only:
        form, capture = _read_pasted_ad(request.user, typed, instance)
    else:
        form, capture = _capture_form(request.user, url, typed, instance)
    capture.files_dropped = bool(request.FILES)
    return form, capture


def _identity(application):
    """What duplicates are matched on, as `find_duplicates` takes it."""
    return {
        "url": application.posting_url,
        "company": application.company.name,
        "role": application.role_title,
    }


def _unconfirmed_duplicates(request, form, before=None):
    """The matches to ask about before saving a valid form; empty when it may be saved.

    "Save anyway" confirms the matches that were on screen, so a change that turns
    up another one asks again. An edit only asks about matches it brings about:
    those of the application as it was (`before`) were accepted when it was saved.
    """
    search = {"owner": request.user, "exclude_pk": form.instance.pk}
    matches = find_duplicates(
        url=form.cleaned_data["posting_url"],
        company=form.cleaned_data["company_name"],
        role=form.cleaned_data["role_title"],
        **search,
    )
    if not matches:
        return []
    accepted = set(request.POST.get("save_anyway", "").split())
    if before:
        accepted |= {str(other.pk) for other in find_duplicates(**before, **search)}
    return matches if any(str(other.pk) not in accepted for other in matches) else []


def _duplicate_context(request, duplicates):
    """For the "Not saved yet" notice above a form that is shown again."""
    return {
        "duplicates": duplicates,
        "confirm_value": " ".join(str(other.pk) for other in duplicates),
        # A browser does not keep chosen files when a page is shown again.
        "dropped_files": [upload.name for upload in request.FILES.values()],
    }


@transaction.atomic
def _save_new_application(request, form):
    """Save a valid new application, or return the form again to confirm a duplicate."""
    # One save per account at a time, so a double click cannot slip past the check.
    get_user_model().objects.select_for_update(no_key=True).get(pk=request.user.pk)
    if duplicates := _unconfirmed_duplicates(request, form):
        return render(
            request,
            "tracker/application_form.html",
            _form_context(form, **_duplicate_context(request, duplicates)),
        )
    application = form.save()
    application.events.create(
        kind=ApplicationEvent.Kind.CREATED,
        to_status=application.status,
        message=f"Added as {application.get_status_display().lower()}.",
    )
    # The ones that are the CV or letter sent are attached already.
    application.attach_files(form.reused)
    logger.info("Application %s created: %s", application.pk, application)
    messages.success(request, f"Saved {application}.")
    for document in dict.fromkeys(form.reused):
        messages.info(request, reused_note(document))
    return redirect(application)


@require_http_methods(["GET", "POST"])
def application_create(request):
    initial = {}
    if company_id := request.GET.get("company"):
        company = Company.objects.filter(owner=request.user, pk=company_id).first()
        if company:
            initial["company_name"] = company.name
    capture = None
    if request.method == "POST" and CAPTURE_BUTTONS & request.POST.keys():
        form, capture = _capture_from_post(request)
    elif request.method == "POST":
        form = ApplicationForm(request.POST, request.FILES, initial=initial, owner=request.user)
        if form.is_valid():
            return _save_new_application(request, form)
    elif url := request.GET.get("url", "").strip():
        form, capture = _capture_form(request.user, url, initial)
    else:
        form = ApplicationForm(initial=initial, owner=request.user)
    return render(request, "tracker/application_form.html", _form_context(form, capture=capture))


@require_http_methods(["GET", "POST"])
def application_edit(request, pk):
    if request.method == "POST" and not CAPTURE_BUTTONS & request.POST.keys():
        return _save_application_edit(request, pk)
    # Fetching a posting can take seconds, so it runs without a transaction or row lock.
    application = get_object_or_404(Application.objects.filter(owner=request.user), pk=pk)
    capture = None
    if request.method == "POST":
        form, capture = _capture_from_post(request, instance=application)
    elif request.GET.get("fetch") and application.posting_url:
        form, capture = _capture_form(
            request.user,
            application.posting_url,
            instance=application,
            refresh_posting=True,
        )
    else:
        form = ApplicationForm(instance=application, owner=request.user)
    return render(
        request,
        "tracker/application_form.html",
        _form_context(form, application=application, capture=capture),
    )


@transaction.atomic
def _save_application_edit(request, pk):
    application = get_object_or_404(
        Application.objects.filter(owner=request.user).select_for_update(), pk=pk
    )
    old_status = application.status
    # Read before validation, which writes the typed values into the instance.
    before = _identity(application)
    form = ApplicationForm(request.POST, request.FILES, instance=application, owner=request.user)
    valid = form.is_valid()
    duplicates = _unconfirmed_duplicates(request, form, before) if valid else []
    if duplicates or not valid:
        return render(
            request,
            "tracker/application_form.html",
            _form_context(
                form,
                application=application,
                **(_duplicate_context(request, duplicates) if duplicates else {}),
            ),
        )
    application = form.save()
    if application.status != old_status:
        application.events.create(
            kind=ApplicationEvent.Kind.STATUS,
            from_status=old_status,
            to_status=application.status,
        )
    if changed := _changed_labels(form):
        application.events.create(
            kind=ApplicationEvent.Kind.EDITED, message="Changed " + ", ".join(changed) + "."
        )
    logger.info("Application %s edited: %s", application.pk, form.changed_data)
    messages.success(request, "Changes saved.")
    return redirect(application)


@require_POST
@transaction.atomic
def application_status(request, pk):
    application = get_object_or_404(
        Application.objects.filter(owner=request.user).select_for_update(), pk=pk
    )
    form = StatusForm(request.POST)
    if form.is_valid():
        old_status = application.status
        old_label = application.get_status_display()
        if application.change_status(form.cleaned_data["status"], form.cleaned_data["note"]):
            logger.info(
                "Application %s status %s -> %s", application.pk, old_label, application.status
            )
            messages.success(request, f"Status changed to {application.get_status_display()}.")
            if (
                old_status == Status.WISHLIST
                and application.status != Status.WISHLIST
                and application.authored_documents.filter(frozen_at__isnull=True).exists()
            ):
                messages.info(
                    request,
                    "Some tailored written documents are not marked sent yet. "
                    "Open them and choose Mark as sent when you have exported what you sent.",
                )
        else:
            messages.info(request, "Status unchanged.")
    else:
        messages.error(request, "Pick a valid status.")
    return redirect(application)


@require_POST
@transaction.atomic
def application_note(request, pk):
    application = get_object_or_404(
        Application.objects.filter(owner=request.user).select_for_update(), pk=pk
    )
    form = NoteForm(request.POST)
    if not form.is_valid():
        if request.POST.get("message", "").strip():
            messages.error(request, " ".join(e for errors in form.errors.values() for e in errors))
        else:
            messages.error(request, "Write a note before saving.")
        return redirect(application)
    message = form.cleaned_data["message"]
    follow_up = form.cleaned_data["next_follow_up"]
    if not application.is_closed and follow_up and follow_up != application.next_follow_up:
        application.next_follow_up = follow_up
        application.save(update_fields=["next_follow_up", "updated_at"])
        message += f"\nNext follow-up set to {date_format(follow_up)}."
    else:
        application.save(update_fields=["updated_at"])
    application.events.create(kind=ApplicationEvent.Kind.NOTE, message=message)
    messages.success(request, "Note added.")
    return redirect(application)


@require_http_methods(["GET", "POST"])
def application_delete(request, pk):
    application = get_object_or_404(
        Application.objects.filter(owner=request.user).select_related("company"), pk=pk
    )
    if request.method == "POST":
        label = str(application)
        application.delete()
        logger.info("Application %s deleted: %s", pk, label)
        messages.success(request, f"Deleted {label}. Its documents are still in the library.")
        return redirect("application-list")
    return render(request, "tracker/application_confirm_delete.html", {"application": application})


def follow_up_list(request):
    today = timezone.localdate()
    due = due_reminders(request.user, today)
    sections = [
        ("overdue", "Overdue", [r for r in due if r.kind == "overdue"]),
        ("today", "Due today", [r for r in due if r.kind == "today"]),
        ("quiet", "Gone quiet", [r for r in due if r.kind == "quiet"]),
        ("upcoming", "Coming up", upcoming_reminders(request.user, today)),
    ]
    return render(
        request,
        "tracker/follow_up_list.html",
        {
            "sections": sections,
            "has_any": any(reminders for _, _, reminders in sections),
            "stale_after_days": settings.STALE_AFTER_DAYS,
            "snooze_form": SnoozeForm(),
        },
    )


def _redirect_back(request, default):
    target = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(target)
    return redirect(default)


@require_POST
def follow_up_done(request, pk):
    application = get_object_or_404(Application.objects.filter(owner=request.user), pk=pk)
    try:
        application.complete_follow_up()
    except ValidationError as error:
        messages.error(request, error.message)
    else:
        logger.info("Application %s follow-up done", application.pk)
        messages.success(request, f"Logged a follow-up on {application}.")
    return _redirect_back(request, "follow-up-list")


@require_POST
def follow_up_snooze(request, pk):
    application = get_object_or_404(Application.objects.filter(owner=request.user), pk=pk)
    form = SnoozeForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Pick how long to snooze for.")
        return _redirect_back(request, "follow-up-list")
    try:
        application.snooze_follow_up(form.cleaned_data["days"])
    except ValidationError as error:
        messages.error(request, error.message)
    else:
        until = application.next_follow_up
        logger.info("Application %s follow-up snoozed until %s", application.pk, until)
        messages.success(request, f"Snoozed {application} until {date_format(until)}.")
    return _redirect_back(request, "follow-up-list")


def weekly_summary(request):
    today = timezone.localdate()
    # Like the e-mail, default to the week containing yesterday: on a Monday
    # that is the week just finished rather than one that has barely started.
    default = week_start(today - timedelta(days=1))
    start = parse_week(request.GET.get("week", "")) or default
    if start > today:
        start = default
    return render(
        request,
        "tracker/summary.html",
        {
            "summary": build_weekly_summary(request.user, start, today),
            "email_configured": bool(settings.WEEKLY_SUMMARY_EMAIL_ENABLED and request.user.email),
            "snooze_form": SnoozeForm(),
        },
    )


def company_list(request):
    # Meta.ordering is not applied to aggregated queries, so order explicitly.
    companies = (
        Company.objects.filter(owner=request.user)
        .order_by(Lower("name"))
        .annotate(
            application_count=Count("applications"),
            open_count=Count(
                "applications",
                filter=Q(applications__status__in=set(Status.values) - CLOSED_STATUSES),
            ),
        )
    )
    return render(request, "tracker/company_list.html", {"companies": companies})


def company_detail(request, pk):
    company = get_object_or_404(Company.objects.filter(owner=request.user), pk=pk)
    return render(
        request,
        "tracker/company_detail.html",
        {"company": company, "applications": company.applications.all()},
    )


@require_http_methods(["GET", "POST"])
def company_edit(request, pk):
    company = get_object_or_404(Company.objects.filter(owner=request.user), pk=pk)
    form = CompanyForm(request.POST or None, instance=company)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Company saved.")
        return redirect(company)
    return render(request, "tracker/company_form.html", {"form": form, "company": company})


@require_http_methods(["GET", "POST"])
def company_delete(request, pk):
    company = get_object_or_404(Company.objects.filter(owner=request.user), pk=pk)
    if company.applications.exists():
        messages.error(request, "Delete or move this company's applications first.")
        return redirect(company)
    if request.method == "POST":
        try:
            company.delete()
        except RestrictedError:
            messages.error(request, "Delete or move this company's applications first.")
            return redirect(company)
        messages.success(request, f"Deleted {company.name}.")
        return redirect("company-list")
    return render(request, "tracker/company_confirm_delete.html", {"company": company})


KIND_HEADINGS = {
    Document.Kind.CV: "CVs",
    Document.Kind.COVER_LETTER: "Cover letters",
    Document.Kind.DIPLOMA: "Diplomas and certificates",
    Document.Kind.TRANSCRIPT: "Transcripts",
    Document.Kind.REFERENCE: "Reference letters",
    Document.Kind.PORTFOLIO: "Portfolios",
    Document.Kind.OTHER: "Other files",
}


def document_list(request):
    documents = Document.objects.filter(owner=request.user).prefetch_related(
        "cv_applications__company",
        "cover_letter_applications__company",
        "attachments__application__company",
    )
    sections = {kind: [] for kind in Document.Kind}
    for document in documents:
        used_in = [
            *document.cv_applications.all(),
            *document.cover_letter_applications.all(),
            *(attachment.application for attachment in document.attachments.all()),
        ]
        sections[document.kind].append((document, used_in))
    return render(
        request,
        "tracker/document_list.html",
        {
            "sections": [(KIND_HEADINGS[kind], items) for kind, items in sections.items() if items],
        },
    )


@require_http_methods(["GET", "POST"])
def document_upload(request):
    if not settings.DOCUMENT_UPLOADS_ENABLED:
        # The page explains why; a POST from an old tab is refused the same way.
        status = 403 if request.method == "POST" else 200
        return render(request, "tracker/document_form.html", status=status)
    form = DocumentForm(
        request.POST or None,
        request.FILES or None,
        initial={"kind": request.GET.get("kind", Document.Kind.CV)},
    )
    if request.method == "POST" and form.is_valid():
        document, created = form.save(owner=request.user)
        if created:
            logger.info("Document %s uploaded: %s", document.pk, document.original_filename)
            messages.success(request, f"Uploaded {document.label}.")
        else:
            logger.info("Document %s uploaded again, kept as it was", document.pk)
            messages.info(
                request,
                f'Already in your documents as "{document.label}" '
                f"({document.get_kind_display()}). Nothing was added.",
            )
        return redirect("document-list")
    return render(request, "tracker/document_form.html", {"form": form})


@require_GET
def document_download(request, pk):
    document = get_object_or_404(Document.objects.filter(owner=request.user), pk=pk)
    try:
        handle = document.file.open("rb")
    except FileNotFoundError:
        logger.error("Document %s file missing from storage: %s", document.pk, document.file.name)
        raise Http404("The file for this document is missing from storage.") from None
    response = FileResponse(
        handle,
        as_attachment=not document.is_viewable or "download" in request.GET,
        filename=document.original_filename,
    )
    response["Cache-Control"] = "private, no-store"
    return response


@require_http_methods(["GET", "POST"])
def document_delete(request, pk):
    documents = Document.objects.filter(owner=request.user)
    document = get_object_or_404(documents, pk=pk)
    in_use = (
        "This document is attached to an application and cannot be deleted. "
        "Remove it from the application first."
    )
    if document.applications().exists():
        messages.error(request, in_use)
        return redirect("document-list")
    if request.method == "POST":
        try:
            with transaction.atomic():
                document = get_object_or_404(documents.select_for_update(), pk=pk)
                # The stored file goes after the commit (tracker.models.delete_document_file).
                document.delete()
        except RestrictedError:
            messages.error(request, in_use)
            return redirect("document-list")
        logger.info("Document %s deleted: %s", pk, document.original_filename)
        messages.success(request, f"Deleted {document.label}.")
        return redirect("document-list")
    return render(request, "tracker/document_confirm_delete.html", {"document": document})
