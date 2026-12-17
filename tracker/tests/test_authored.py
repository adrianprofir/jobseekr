"""Written Markdown documents, diffs, export and send snapshots."""

import shutil
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from tracker.authored_export import ExportError
from tracker.models import AuthoredDocument, Document, Status
from tracker.tests.word_template import word_template

pytestmark = pytest.mark.django_db

SAMPLE_MD = "# Jane Example\n\nBackend developer.\n"
EXPORT_STRUCTURE_MD = """# Title

## Section

### Subsection title

- first bullet
- second bullet

| Skill | Level |
| ----- | ----- |
| Python | Strong |
| SQL | Strong |
"""
BRANDED_REFERENCE = Path(__file__).resolve().parent / "fixtures" / "branded-reference.docx"
DOCX = b"PK\x03\x04" + b"\x00" * 32
PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture
def export_stub(monkeypatch):
    def fake_export(markdown, *, owner):
        assert markdown
        assert owner is not None
        return DOCX, PDF

    monkeypatch.setattr("tracker.authored_freeze.export_markdown", fake_export)
    monkeypatch.setattr("tracker.authored_export.export_markdown", fake_export)
    monkeypatch.setattr("tracker.authored_export.export_markdown_to_docx", lambda md, owner: DOCX)


@pytest.fixture
def base_doc(user):
    return AuthoredDocument.objects.create(
        owner=user,
        kind=AuthoredDocument.Kind.CV,
        name="Base CV",
        body=SAMPLE_MD,
    )


def test_hub_requires_login(client):
    response = client.get(reverse("authored-hub"))
    assert response.status_code == 302


def test_empty_new_document_editor(auth_client, user):
    response = auth_client.post(
        reverse("authored-create"),
        {"kind": "cv", "name": "Empty draft", "body": ""},
    )
    assert response.status_code == 302
    document = AuthoredDocument.objects.get(owner=user, name="Empty draft")
    response = auth_client.get(reverse("authored-edit", args=[document.pk]))
    html = response.content.decode()
    assert "undefined" not in html.lower()
    assert '<textarea id="id_body"' in html


def test_create_base_and_open_editor(auth_client, user):
    response = auth_client.post(
        reverse("authored-create"),
        {"kind": "cv", "name": "My CV", "body": SAMPLE_MD},
    )
    assert response.status_code == 302
    document = AuthoredDocument.objects.get(owner=user, name="My CV")
    response = auth_client.get(reverse("authored-edit", args=[document.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Markdown" in html
    assert "Jane Example" in html
    assert "undefined" not in html.lower()


def test_copy_names_tailored_document_after_application(auth_client, application, base_doc):
    response = auth_client.post(
        reverse("application-authored-copy", args=[application.pk]),
        {"base": base_doc.pk},
    )
    assert response.status_code == 302
    copy = AuthoredDocument.objects.get(application=application)
    assert copy.name.endswith(application.role_title)
    assert copy.name != base_doc.name


def test_autosave_requires_body_field(auth_client, application, base_doc):
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=base_doc.kind,
        name="Copy",
        body=SAMPLE_MD,
    )
    url = reverse("authored-application-edit", args=[application.pk, copy.pk])
    response = auth_client.post(
        url,
        data='{"name": "x"}',
        content_type="application/json",
        HTTP_X_REQUESTED_WITH="save",
    )
    assert response.status_code == 400


def test_copy_tailored_and_diff(auth_client, user, application, base_doc):
    response = auth_client.post(
        reverse("application-authored-copy", args=[application.pk]),
        {"base": base_doc.pk},
    )
    assert response.status_code == 302
    copy = AuthoredDocument.objects.get(application=application)
    copy.body = SAMPLE_MD + "\nExtra line for Nordlys.\n"
    copy.save()
    response = auth_client.get(reverse("authored-diff", args=[copy.pk]))
    assert response.status_code == 200
    assert "diff-left-text" in response.content.decode()


def test_form_saved_bodies_use_unix_newlines_so_the_diff_matches_the_base(
    auth_client, user, application
):
    # A browser posts textarea newlines as CRLF; the autosave sends LF.
    body = "# Jane\r\n\r\n- one\r\n- two"
    response = auth_client.post(
        reverse("authored-create"), {"kind": "cv", "name": "Base", "body": body}
    )
    assert response.status_code == 302
    base = AuthoredDocument.objects.get(name="Base")
    assert base.body == "# Jane\n\n- one\n- two"

    auth_client.post(reverse("application-authored-copy", args=[application.pk]), {"base": base.pk})
    copy = AuthoredDocument.objects.get(application=application)
    assert copy.body == base.body
    response = auth_client.post(
        reverse("authored-application-edit", args=[application.pk, copy.pk]),
        {"kind": "cv", "name": copy.name, "body": "# Jane\r\n\r\n- one\r\n- two\r\n- three"},
    )
    assert response.status_code == 302
    copy.refresh_from_db()
    assert "\r" not in copy.body
    assert copy.body.startswith(base.body)


def test_mark_sent_reuses_cached_export_bytes(auth_client, application, base_doc, monkeypatch):
    calls = {"n": 0}

    def fake_export(markdown, *, owner):
        calls["n"] += 1
        return DOCX, PDF

    monkeypatch.setattr("tracker.authored_freeze.export_markdown", fake_export)
    monkeypatch.setattr("tracker.authored_views.export_markdown", fake_export)
    monkeypatch.setattr("tracker.authored_views.export_markdown_to_docx", lambda md, owner: DOCX)
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=AuthoredDocument.Kind.CV,
        name="Cached CV",
        body=SAMPLE_MD,
    )
    auth_client.get(reverse("authored-export", args=[copy.pk, "pdf"]))
    assert calls["n"] == 1
    response = auth_client.post(
        reverse("authored-mark-sent", args=[application.pk, copy.pk]),
        {"fmt": AuthoredDocument.SentFormat.PDF},
    )
    assert response.status_code == 302
    assert calls["n"] == 1


def test_mark_sent_freezes_pdf_and_links_library(auth_client, application, base_doc, export_stub):
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=AuthoredDocument.Kind.CV,
        name="Tailored CV",
        body=SAMPLE_MD,
    )
    response = auth_client.post(
        reverse("authored-mark-sent", args=[application.pk, copy.pk]),
        {"fmt": AuthoredDocument.SentFormat.PDF},
    )
    assert response.status_code == 302
    copy.refresh_from_db()
    assert copy.is_frozen
    assert copy.sent_format == AuthoredDocument.SentFormat.PDF
    assert copy.frozen_pdf.name
    application.refresh_from_db()
    assert application.cv_id is not None
    sent = Document.objects.get(pk=application.cv_id)
    assert sent.original_filename.endswith(".pdf")


def test_frozen_download_serves_stored_file_not_rerender(
    auth_client, application, base_doc, monkeypatch
):
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=AuthoredDocument.Kind.CV,
        name="Tailored CV",
        body=SAMPLE_MD,
        frozen_body=SAMPLE_MD,
        frozen_at=timezone.now(),
        sent_format=AuthoredDocument.SentFormat.PDF,
    )
    copy.frozen_pdf.save("frozen.pdf", ContentFile(PDF), save=True)

    def fail_export(*_a, **_k):
        raise ExportError("should not run")

    monkeypatch.setattr("tracker.authored_export.export_markdown", fail_export)
    response = auth_client.get(reverse("authored-export", args=[copy.pk, "pdf"]))
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == PDF


def test_status_change_does_not_auto_freeze(auth_client, application, base_doc, export_stub):
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=AuthoredDocument.Kind.CV,
        name="Draft CV",
        body=SAMPLE_MD,
    )
    application.cv = None
    application.status = Status.WISHLIST
    application.save()
    response = auth_client.post(
        reverse("application-status", args=[application.pk]),
        {"status": Status.APPLIED, "note": ""},
    )
    assert response.status_code == 302
    copy.refresh_from_db()
    assert not copy.is_frozen
    application.refresh_from_db()
    assert application.cv_id is None


def test_mark_sent_without_replace_keeps_existing_cv(
    auth_client, application, base_doc, export_stub, user, cv
):
    existing = cv
    application.cv = existing
    application.save()
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=AuthoredDocument.Kind.CV,
        name="New draft",
        body=SAMPLE_MD,
    )
    response = auth_client.post(
        reverse("authored-mark-sent", args=[application.pk, copy.pk]),
        {"fmt": AuthoredDocument.SentFormat.PDF},
    )
    assert response.status_code == 302
    application.refresh_from_db()
    assert application.cv_id == existing.pk


def test_mark_sent_export_failure_is_visible(auth_client, application, base_doc, monkeypatch):
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=AuthoredDocument.Kind.CV,
        name="Tailored CV",
        body=SAMPLE_MD,
    )

    def fail(*_a, **_k):
        raise ExportError("converter missing")

    monkeypatch.setattr("tracker.authored_freeze.export_markdown", fail)
    response = auth_client.post(
        reverse("authored-mark-sent", args=[application.pk, copy.pk]),
        {"fmt": AuthoredDocument.SentFormat.PDF},
    )
    assert response.status_code == 302
    copy.refresh_from_db()
    assert not copy.is_frozen


def test_editor_save_persists_name(auth_client, application, base_doc):
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=AuthoredDocument.Kind.CV,
        name="Original",
        body="original body",
    )
    url = reverse("authored-application-edit", args=[application.pk, copy.pk])
    response = auth_client.post(
        url,
        {
            "kind": AuthoredDocument.Kind.CV,
            "name": "Renamed",
            "body": "changed body",
        },
    )
    assert response.status_code == 302
    copy.refresh_from_db()
    assert copy.name == "Renamed"
    assert copy.body == "changed body"


@override_settings(DEMO_MODE=True, SANDBOX_MAX_AUTHORED_COPIES_PER_APPLICATION=1)
def test_demo_limits_tailored_copies(auth_client, application, base_doc):
    AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=base_doc.kind,
        name="First copy",
        body=base_doc.body,
    )
    response = auth_client.post(
        reverse("application-authored-copy", args=[application.pk]),
        {"base": base_doc.pk},
    )
    assert response.status_code == 403


def test_replace_style_template_deletes_old_file(
    auth_client, user, settings, tmp_path, django_capture_on_commit_callbacks
):
    settings.MEDIA_ROOT = tmp_path
    upload1 = SimpleUploadedFile(
        "style1.docx", word_template(), content_type="application/octet-stream"
    )
    response = auth_client.post(reverse("authored-style"), {"file": upload1})
    assert response.status_code == 302
    template = user.export_style_template
    first_path = template.file.name

    upload2 = SimpleUploadedFile(
        "style2.docx", word_template(), content_type="application/octet-stream"
    )
    with django_capture_on_commit_callbacks(execute=True):
        auth_client.post(reverse("authored-style"), {"file": upload2})
    assert not default_storage.exists(first_path)


def test_csp_header_on_authenticated_page(auth_client):
    response = auth_client.get(reverse("authored-hub"))
    assert "Content-Security-Policy" in response.headers
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]


def test_autosave_stale_revision_rejected(auth_client, application, base_doc):
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=AuthoredDocument.Kind.CV,
        name="Copy",
        body="one",
    )
    revision = copy.updated_at.isoformat()
    url = reverse("authored-application-edit", args=[application.pk, copy.pk])
    copy.body = "two"
    copy.save()
    response = auth_client.post(
        url,
        data=f'{{"body": "stale write", "revision": "{revision}"}}',
        content_type="application/json",
        HTTP_X_REQUESTED_WITH="save",
    )
    assert response.status_code == 409


def test_other_user_gets_404(auth_client, user, django_user_model, base_doc):
    stranger = django_user_model.objects.create_user(username="other", password="x")
    client = auth_client
    client.force_login(stranger)
    response = client.get(reverse("authored-edit", args=[base_doc.pk]))
    assert response.status_code == 404


@pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc is required")
def test_export_docx_preserves_lists_headings_and_tables(user):
    from tracker.authored_export import export_markdown_to_docx

    docx = export_markdown_to_docx(EXPORT_STRUCTURE_MD, owner=user)
    with zipfile.ZipFile(BytesIO(docx)) as archive:
        document_xml = archive.read("word/document.xml").decode()
    assert 'w:val="Title"' in document_xml
    assert 'w:val="Heading1"' in document_xml
    assert 'w:val="Heading2"' in document_xml
    assert "w:numPr" in document_xml
    assert "w:tbl" in document_xml


@pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc is required")
def test_user_template_without_numbering_still_exports_lists(
    user, django_capture_on_commit_callbacks
):

    from tracker.authored_export import export_markdown_to_docx
    from tracker.authored_reference import DEFAULT_REFERENCE
    from tracker.models import ExportStyleTemplate

    stripped = BytesIO()
    with (
        zipfile.ZipFile(DEFAULT_REFERENCE) as source,
        zipfile.ZipFile(stripped, "w", zipfile.ZIP_DEFLATED) as dest,
    ):
        for info in source.infolist():
            if info.filename == "word/numbering.xml":
                continue
            dest.writestr(info, source.read(info.filename))
    upload = SimpleUploadedFile(
        "stripped.docx", stripped.getvalue(), content_type="application/octet-stream"
    )
    with django_capture_on_commit_callbacks(execute=True):
        ExportStyleTemplate.objects.create(
            owner=user,
            file=upload,
            original_filename="stripped.docx",
        )
    docx = export_markdown_to_docx("- one\n- two\n\n### Heading\n", owner=user)
    with zipfile.ZipFile(BytesIO(docx)) as archive:
        document_xml = archive.read("word/document.xml").decode()
    assert "w:numPr" in document_xml
    assert 'w:val="Heading2"' in document_xml


@pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc is required")
def test_branded_template_styles_appear_in_export(user, django_capture_on_commit_callbacks):
    from django.core.files import File

    from tracker.authored_export import export_markdown_to_docx
    from tracker.models import ExportStyleTemplate

    assert BRANDED_REFERENCE.is_file()
    with (
        BRANDED_REFERENCE.open("rb") as handle,
        django_capture_on_commit_callbacks(execute=True),
    ):
        ExportStyleTemplate.objects.create(
            owner=user,
            file=File(handle, name="branded.docx"),
            original_filename="branded.docx",
        )
    docx = export_markdown_to_docx("# Name\n\n## Heading\n\nParagraph.\n", owner=user)
    with zipfile.ZipFile(BytesIO(docx)) as archive:
        styles_xml = archive.read("word/styles.xml").decode()
        document_xml = archive.read("word/document.xml").decode()
    assert "C00000" in styles_xml
    assert "Palatino" in styles_xml
    assert 'w:val="Heading1"' in document_xml


def test_base_changed_since_copy(base_doc, application):
    copy = AuthoredDocument.objects.create(
        owner=application.owner,
        application=application,
        source_base=base_doc,
        kind=base_doc.kind,
        name="Copy",
        body=base_doc.body,
        copied_at=base_doc.updated_at,
    )
    assert not copy.base_changed_since_copy()
    base_doc.body = "updated"
    base_doc.save()
    copy.refresh_from_db()
    assert copy.base_changed_since_copy()
