"""The Files section of an application: the CV and letter sent, diplomas and everything else."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse

from tracker.models import Application, ApplicationEvent, Attachment, AuthoredDocument, Document

from .conftest import PDF_BYTES, make_docx, make_pdf, other_pdf

pytestmark = pytest.mark.django_db

JPG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
Kind = Document.Kind


def add_document(owner, kind, label):
    upload = other_pdf(f"{label}.pdf")
    return Document.objects.create(
        owner=owner,
        kind=kind,
        label=label,
        file=upload,
        original_filename=upload.name,
        size=upload.size,
    )


@pytest.fixture
def diploma(user):
    return add_document(user, Kind.DIPLOMA, "BSc diploma")


@pytest.fixture
def empty_application(company):
    return Application.objects.create(owner=company.owner, company=company, role_title="Tester")


def url(name, application, document=None):
    args = [application.pk] if document is None else [application.pk, document.pk]
    return reverse(f"application-{name}", args=args)


def labels(application):
    return [document.label for document in Application.objects.get(pk=application.pk).files()]


def as_script(client, path, data=None):
    return client.post(path, data or {}, headers={"X-Requested-With": "fetch"})


# Uploading


def test_upload_several_files_at_once(auth_client, application, private_media):
    response = auth_client.post(
        url("files-upload", application),
        {"kind": Kind.DIPLOMA, "files": [other_pdf("BSc.pdf"), make_docx("MSc.docx")]},
    )

    assert response.status_code == 302
    assert response["Location"] == f"{application.get_absolute_url()}#files"
    assert labels(application) == ["CV backend", "BSc", "MSc"]
    for document in Document.objects.filter(kind=Kind.DIPLOMA):
        assert document.owner == application.owner
        assert (private_media / document.file.name).exists()


def test_uploading_from_the_page_returns_the_updated_parts(auth_client, application):
    response = as_script(
        auth_client,
        url("files-upload", application),
        {"kind": Kind.TRANSCRIPT, "label": "Grades 2019", "files": other_pdf("scan.pdf")},
    )

    data = response.json()
    assert data["ok"] is True
    assert data["message"] == "Attached Grades 2019."
    assert data["count"] == 2
    assert "Grades 2019" in data["html"]["list"]
    assert "Attached Grades 2019 (Transcript)." in data["html"]["history"]


def test_first_cv_and_letter_become_the_ones_sent(auth_client, empty_application):
    for kind in (Kind.COVER_LETTER, Kind.CV):
        auth_client.post(
            url("files-upload", empty_application),
            {"kind": kind, "files": other_pdf(f"{kind}.pdf")},
        )

    empty_application.refresh_from_db()
    assert empty_application.cv.label == "cv"
    assert empty_application.cover_letter.label == "cover_letter"
    assert not empty_application.attachments.exists()
    assert labels(empty_application) == ["cv", "cover_letter"]


def test_second_cv_is_added_next_to_the_one_sent(auth_client, application, cv):
    auth_client.post(
        url("files-upload", application), {"kind": Kind.CV, "files": other_pdf("Final CV.pdf")}
    )

    application.refresh_from_db()
    assert application.cv == cv
    assert labels(application) == ["CV backend", "Final CV"]


@pytest.mark.parametrize(
    ("name", "content", "content_type"),
    [
        ("diploma.jpg", JPG_BYTES, "image/jpeg"),
        ("diploma.JPEG", JPG_BYTES, "image/jpeg"),
        ("diploma.png", PNG_BYTES, "image/png"),
    ],
)
def test_scanned_images_are_accepted_and_shown_in_the_browser(
    auth_client, application, name, content, content_type
):
    auth_client.post(
        url("files-upload", application),
        {"kind": Kind.DIPLOMA, "files": SimpleUploadedFile(name, content)},
    )

    document = Document.objects.get(kind=Kind.DIPLOMA)
    response = auth_client.get(document.get_absolute_url())
    assert b"".join(response.streaming_content) == content
    assert response["Content-Type"] == content_type
    assert response["Content-Disposition"].startswith("inline")
    assert response["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize(
    ("name", "content", "error"),
    [
        ("diploma.svg", b"<svg/>", "Upload a PDF, DOCX, JPG or PNG file."),
        ("diploma.png", b"<html>", "This does not look like a valid PNG file."),
        ("diploma.jpg", PNG_BYTES, "This does not look like a valid JPG file."),
        ("diploma.pdf", b"", "The submitted file is empty."),
    ],
)
def test_upload_refuses_what_is_not_a_document(auth_client, application, name, content, error):
    response = as_script(
        auth_client,
        url("files-upload", application),
        {"kind": Kind.DIPLOMA, "files": SimpleUploadedFile(name, content)},
    )

    assert response.status_code == 400
    assert response.json() == {"ok": False, "error": error}
    assert labels(application) == ["CV backend"]


def test_upload_refuses_oversized_files(auth_client, application, settings):
    settings.DOCUMENT_MAX_UPLOAD_MB = 0

    response = as_script(
        auth_client, url("files-upload", application), {"kind": Kind.OTHER, "files": make_pdf()}
    )

    assert response.json()["error"] == "The file is larger than 0 MB."


def test_one_bad_file_among_several_is_named_and_nothing_is_stored(
    auth_client, application, private_media
):
    response = auth_client.post(
        url("files-upload", application),
        {"kind": Kind.OTHER, "files": [make_pdf("good.pdf"), SimpleUploadedFile("bad.exe", b"MZ")]},
        follow=True,
    )

    assert "bad.exe: Upload a PDF, DOCX, JPG or PNG file." in response.content.decode()
    assert labels(application) == ["CV backend"]
    assert Document.objects.count() == 1


def test_upload_without_a_file_or_a_known_kind_is_refused(auth_client, application):
    path = url("files-upload", application)
    assert as_script(auth_client, path, {"kind": Kind.OTHER}).status_code == 400
    assert as_script(auth_client, path, {"kind": "x", "files": make_pdf()}).status_code == 400


# The same file again


def test_uploading_a_library_file_again_attaches_the_one_there(
    auth_client, application, empty_application, cv, private_media
):
    stored = sorted(private_media.rglob("*"))

    response = as_script(
        auth_client,
        url("files-upload", empty_application),
        {"kind": Kind.CV, "label": "Another name", "files": make_pdf("renamed.pdf")},
    )

    assert response.json()["message"] == (
        'Already in your documents as "CV backend" (CV) - attached it.'
    )
    assert response.json()["reused"] is True
    assert Document.objects.get() == cv
    assert sorted(private_media.rglob("*")) == stored
    empty_application.refresh_from_db()
    assert empty_application.cv == cv


def test_uploading_an_attached_file_again_changes_nothing(auth_client, application, cv):
    response = as_script(
        auth_client, url("files-upload", application), {"kind": Kind.OTHER, "files": make_pdf()}
    )

    assert response.json()["message"] == (
        'Already attached to this application as "CV backend" (CV).'
    )
    assert response.json()["count"] == 1
    assert Document.objects.get() == cv
    assert not application.events.exists()


def test_the_same_file_twice_in_one_upload_is_stored_once(auth_client, application):
    page = auth_client.post(
        url("files-upload", application),
        {"kind": Kind.DIPLOMA, "files": [other_pdf("a.pdf"), other_pdf("a.pdf")]},
        follow=True,
    ).content.decode()

    assert labels(application) == ["CV backend", "a"]
    assert "Attached a." in page
    assert "Already" not in page


def test_new_and_known_files_together_are_told_apart(auth_client, empty_application, cv):
    response = as_script(
        auth_client,
        url("files-upload", empty_application),
        {"kind": Kind.CV, "files": [other_pdf("new.pdf"), make_pdf()]},
    )

    assert response.json()["message"] == (
        'Attached new. Already in your documents as "CV backend" (CV) - attached it.'
    )


def test_of_two_old_copies_the_attached_one_is_recognised(auth_client, application, user, cv):
    """Copies from before duplicates were detected do not get attached next to each other."""
    copy = Document.objects.create(
        owner=user,
        kind=Kind.CV,
        label="Copy",
        file=make_pdf(),
        original_filename="cv.pdf",
        size=cv.size,
    )
    application.cv = copy
    application.save()

    auth_client.post(url("files-upload", application), {"kind": Kind.CV, "files": make_pdf()})

    assert labels(application) == ["Copy"]


def test_same_size_but_different_content_is_another_document(auth_client, application, cv):
    changed = PDF_BYTES.replace(b"1.7", b"1.4")
    assert len(changed) == len(PDF_BYTES)

    auth_client.post(
        url("files-upload", application), {"kind": Kind.CV, "files": make_pdf("v2.pdf", changed)}
    )

    assert labels(application) == ["CV backend", "v2"]


def test_another_accounts_identical_file_is_not_reused_or_mentioned(
    auth_client, empty_application, django_user_model
):
    stranger = django_user_model.objects.create_user(username="stranger", password="x")
    theirs = add_document(stranger, Kind.CV, "Shared")

    response = as_script(
        auth_client,
        url("files-upload", empty_application),
        {"kind": Kind.CV, "files": other_pdf("Shared.pdf")},
    )

    assert response.json()["message"] == "Attached Shared."
    empty_application.refresh_from_db()
    assert empty_application.cv != theirs
    assert empty_application.cv.owner == empty_application.owner


def test_a_library_file_missing_from_storage_does_not_block_uploading_it_again(
    auth_client, empty_application, cv
):
    cv.file.storage.delete(cv.file.name)

    auth_client.post(url("files-upload", empty_application), {"kind": Kind.CV, "files": make_pdf()})

    assert Document.objects.count() == 2
    assert labels(empty_application) == ["cv"]


def test_the_documents_page_keeps_one_copy(auth_client, cv):
    page = auth_client.post(
        reverse("document-upload"), {"kind": Kind.OTHER, "file": make_pdf()}, follow=True
    ).content.decode()

    assert Document.objects.get() == cv
    assert "Already in your documents as" in page
    assert "Nothing was added." in page


@pytest.mark.parametrize("stored_as", [Kind.CV, Kind.OTHER])
def test_a_new_application_reuses_the_library_file(auth_client, user, stored_as):
    stored = add_document(user, stored_as, "My CV")

    page = auth_client.post(
        reverse("application-create"),
        {
            "company_name": "Initech",
            "role_title": "Developer",
            "status": "applied",
            "new_cv": other_pdf("My CV.pdf"),
        },
        follow=True,
    ).content.decode()

    application = Application.objects.get()
    assert Document.objects.get() == stored
    assert application.files() == [stored]
    # Filed as something else, it is attached but not recorded as the CV sent.
    assert application.cv == (stored if stored_as == Kind.CV else None)
    assert "Already in your documents as" in page


def test_the_documents_page_tells_roles_at_one_company_apart(
    auth_client, application, empty_application, diploma
):
    for target in (application, empty_application):
        target.attach_files([diploma])

    page = auth_client.get(reverse("document-list")).content.decode()

    assert ">Acme - Backend Engineer</a>" in page
    assert ">Acme - Tester</a>" in page


# Attaching from the library


def test_a_diploma_is_reused_across_applications(
    auth_client, application, empty_application, diploma
):
    for target in (application, empty_application):
        auth_client.post(url("files-attach", target), {"document": [diploma.pk]})

    assert labels(application) == ["CV backend", "BSc diploma"]
    assert labels(empty_application) == ["BSc diploma"]
    assert Document.objects.filter(kind=Kind.DIPLOMA).count() == 1
    page = auth_client.get(reverse("document-list"))
    ((_, rows),) = [s for s in page.context["sections"] if s[0] == "Diplomas and certificates"]
    assert rows == [(diploma, [application, empty_application])]


def test_attaching_twice_changes_nothing(auth_client, application, cv, diploma):
    for _ in range(2):
        auth_client.post(url("files-attach", application), {"document": [cv.pk, diploma.pk]})

    assert labels(application) == ["CV backend", "BSc diploma"]
    assert application.events.count() == 1


def test_the_picker_offers_only_what_is_not_attached(auth_client, application, cv, diploma):
    page = auth_client.get(application.get_absolute_url())
    assert page.context["library"] == [diploma]

    response = as_script(
        auth_client, url("files-attach", application), {"document": [str(diploma.pk)]}
    )
    assert response.json()["html"]["picker"].strip() == ""


def test_attaching_nothing_is_refused(auth_client, application):
    response = as_script(auth_client, url("files-attach", application))

    assert response.status_code == 400
    assert response.json()["error"] == "Pick at least one document."


# Removing, and which one was sent


def test_remove_detaches_and_keeps_the_library_file(
    auth_client, application, diploma, private_media, django_capture_on_commit_callbacks
):
    application.attach_files([diploma])

    with django_capture_on_commit_callbacks(execute=True):
        response = as_script(auth_client, url("file-remove", application, diploma))

    assert response.json()["removed"] == diploma.pk
    assert labels(application) == ["CV backend"]
    assert (private_media / diploma.file.name).exists()
    assert application.events.first().message == "Removed BSc diploma (Diploma or certificate)."


def test_remove_clears_the_cv_sent(auth_client, application, cv):
    auth_client.post(url("file-remove", application, cv))

    application.refresh_from_db()
    assert application.cv is None
    assert Document.objects.filter(pk=cv.pk).exists()


def test_removing_what_is_not_attached_is_not_found(auth_client, application, diploma):
    assert auth_client.post(url("file-remove", application, diploma)).status_code == 404


def test_use_another_cv_as_the_one_sent(auth_client, application, user, cv):
    final = add_document(user, Kind.CV, "Final CV")
    application.attach_files([final])

    auth_client.post(url("file-sent", application, final))

    application.refresh_from_db()
    assert application.cv == final
    assert labels(application) == ["Final CV", "CV backend"]
    assert application.events.first().message == "Recorded Final CV as the CV sent."


def test_a_diploma_cannot_be_the_cv_sent(auth_client, application, cv, diploma):
    application.attach_files([diploma])

    response = as_script(auth_client, url("file-sent", application, diploma))

    assert response.status_code == 400
    application.refresh_from_db()
    assert application.cv == cv


def test_only_an_attached_cv_can_become_the_one_sent(auth_client, application, user):
    loose = add_document(user, Kind.CV, "Loose CV")
    assert auth_client.post(url("file-sent", application, loose)).status_code == 404


def test_a_document_is_attached_once(application, diploma):
    application.attach_files([diploma])
    with pytest.raises(IntegrityError), transaction.atomic():
        Attachment.objects.create(application=application, document=diploma)


# The library


def test_an_attached_document_cannot_be_deleted_until_it_is_removed(
    auth_client, application, diploma
):
    application.attach_files([diploma])
    delete = reverse("document-delete", args=[diploma.pk])

    page = auth_client.post(delete, follow=True).content.decode()
    assert "Remove it from the application first." in page
    assert Document.objects.filter(pk=diploma.pk).exists()

    application.detach_file(diploma)
    auth_client.post(delete)
    assert not Document.objects.filter(pk=diploma.pk).exists()


def test_deleting_an_application_keeps_its_files_in_the_library(auth_client, application, diploma):
    application.attach_files([diploma])
    auth_client.post(reverse("application-delete", args=[application.pk]))

    assert set(Document.objects.values_list("label", flat=True)) == {"CV backend", "BSc diploma"}
    assert not Attachment.objects.exists()


def test_deleting_an_account_deletes_attached_files(
    user, application, diploma, private_media, django_capture_on_commit_callbacks
):
    application.attach_files([diploma])
    path = private_media / diploma.file.name
    with django_capture_on_commit_callbacks(execute=True):
        user.delete()

    assert not Document.objects.exists()
    assert not path.exists()


# The pages around it


def test_overview_counts_files_besides_the_cv_and_letter(auth_client, application, user, diploma):
    application.attach_files([diploma, add_document(user, Kind.PORTFOLIO, "Work samples")])

    response = auth_client.get(reverse("application-list"))

    assert "2 more files attached" in response.content.decode()
    assert dict((v, n) for v, _, n in response.context["status_filters"])["applied"] == 1


def test_editing_an_application_leaves_its_files_alone(auth_client, application, cv, diploma):
    application.attach_files([diploma])
    path = reverse("application-edit", args=[application.pk])
    page = auth_client.get(path).content.decode()
    assert 'type="file"' not in page
    assert f"{application.get_absolute_url()}#files" in page

    # A form opened before the files moved to the application page still sends these.
    auth_client.post(
        path, {"company_name": "Acme", "role_title": "Lead", "status": "applied", "cv": ""}
    )

    application.refresh_from_db()
    assert application.role_title == "Lead"
    assert application.cv == cv
    assert labels(application) == ["CV backend", "BSc diploma"]


def test_wishlist_application_does_not_claim_its_cv_was_sent(auth_client, application):
    page = " ".join(auth_client.get(application.get_absolute_url()).content.decode().split())
    assert "CV sent</span>" in page
    Application.objects.update(status="wishlist")
    page = " ".join(auth_client.get(application.get_absolute_url()).content.decode().split())
    assert "CV to send</span>" in page


# Marking a written document as sent


@pytest.fixture
def mark_sent(auth_client, application, monkeypatch):
    monkeypatch.setattr(
        "tracker.authored_freeze.export_markdown", lambda body, owner: (b"", PDF_BYTES)
    )

    def run(kind, **data):
        written = AuthoredDocument.objects.create(
            owner=application.owner, application=application, kind=kind, name="Tailored", body="# A"
        )
        path = reverse("authored-mark-sent", args=[application.pk, written.pk])
        auth_client.post(path, {"fmt": "pdf", **data})
        written.refresh_from_db()
        application.refresh_from_db()
        return written.sent_document

    return run


def test_marking_sent_without_replacing_adds_the_file(mark_sent, application, cv):
    sent = mark_sent("cv")

    assert application.cv == cv
    assert application.files() == [cv, sent]


def test_marking_sent_with_replacing_takes_over(mark_sent, application):
    sent = mark_sent("cv", replace_attachment="on")

    assert application.cv == sent
    assert application.files() == [sent]


def test_marking_another_kind_of_document_sent_attaches_it(mark_sent, application, cv):
    sent = mark_sent("other")

    assert sent.kind == Kind.OTHER
    assert application.files() == [cv, sent]


# Privacy and the demo


def test_another_accounts_files_and_applications_are_not_found(
    auth_client, application, diploma, django_user_model
):
    stranger = django_user_model.objects.create_user(username="stranger", password="x")
    theirs = add_document(stranger, Kind.DIPLOMA, "Their diploma")

    response = as_script(auth_client, url("files-attach", application), {"document": [theirs.pk]})
    assert response.status_code == 400
    assert "Their diploma" not in response.content.decode()
    assert auth_client.get(theirs.get_absolute_url()).status_code == 404

    auth_client.force_login(stranger)
    application.attach_files([diploma])
    for name in ("file-remove", "file-sent"):
        assert auth_client.post(url(name, application, diploma)).status_code == 404
    for name in ("files-upload", "files-attach"):
        assert auth_client.post(url(name, application)).status_code == 404
    assert labels(application) == ["CV backend", "BSc diploma"]


def test_files_need_a_login_and_a_post(client, auth_client, application, diploma):
    assert auth_client.get(url("files-upload", application)).status_code == 405
    auth_client.logout()
    response = client.post(url("files-attach", application), {"document": [diploma.pk]})
    assert response["Location"].startswith(reverse("login"))
    assert labels(application) == ["CV backend"]


def test_demo_attaches_samples_but_takes_no_uploads(
    auth_client, demo_mode, application, diploma, private_media
):
    page = auth_client.get(application.get_absolute_url()).content.decode()
    assert 'type="file"' not in page
    assert "Uploads are switched off in this demo." in page

    before = sorted(private_media.rglob("*"))
    response = as_script(
        auth_client, url("files-upload", application), {"kind": Kind.CV, "files": make_pdf()}
    )
    assert response.status_code == 403
    assert sorted(private_media.rglob("*")) == before

    auth_client.post(url("files-attach", application), {"document": [diploma.pk]})
    assert labels(application) == ["CV backend", "BSc diploma"]


def test_file_changes_are_logged_as_file_events(application, diploma):
    application.attach_files([diploma])
    assert application.events.get().kind == ApplicationEvent.Kind.FILES
