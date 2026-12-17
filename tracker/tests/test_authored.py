"""Written Markdown documents, diffs, export and send snapshots."""

import pytest
from django.urls import reverse

from tracker.models import AuthoredDocument, Document

pytestmark = pytest.mark.django_db

SAMPLE_MD = "# Jane Example\n\nBackend developer.\n"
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


def test_create_base_and_open_editor(auth_client, user):
    response = auth_client.post(
        reverse("authored-create"),
        {"kind": "cv", "name": "My CV", "body": SAMPLE_MD},
    )
    assert response.status_code == 302
    document = AuthoredDocument.objects.get(owner=user, name="My CV")
    response = auth_client.get(reverse("authored-edit", args=[document.pk]))
    assert response.status_code == 200
    assert "Markdown" in response.content.decode()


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


def test_mark_sent_freezes_and_links_library(auth_client, application, base_doc, export_stub):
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
    )
    assert response.status_code == 302
    copy.refresh_from_db()
    assert copy.is_frozen
    application.refresh_from_db()
    assert application.cv_id is not None
    assert Document.objects.filter(pk=application.cv_id).exists()


def test_other_user_gets_404(auth_client, user, django_user_model, base_doc):
    stranger = django_user_model.objects.create_user(username="other", password="x")
    client = auth_client
    client.force_login(stranger)
    response = client.get(reverse("authored-edit", args=[base_doc.pk]))
    assert response.status_code == 404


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
