"""Recent downloads are kept for mark-as-sent, and never longer than their document or TTL."""

import threading
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import connection, transaction
from django.urls import reverse
from django.utils import timezone

from tracker import authored_export_cache
from tracker.authored_export_cache import TTL, recall_export, remember_export
from tracker.models import AuthoredDocument, CachedExport

pytestmark = pytest.mark.django_db


def written(user, name="CV", **fields):
    return AuthoredDocument.objects.create(owner=user, kind="cv", name=name, body="# Me", **fields)


def age(document, by):
    CachedExport.objects.filter(document=document).update(created_at=timezone.now() - by)


def test_a_download_is_recalled_until_the_document_changes(user):
    document = written(user)
    remember_export(document, "pdf", b"first")
    remember_export(document, "pdf", b"second")

    assert recall_export(document, "pdf") == b"second"
    assert recall_export(document, "docx") is None
    document.body = "# Changed"
    document.save()
    assert recall_export(document, "pdf") is None


def test_a_download_past_its_lifetime_is_not_recalled(user):
    document = written(user)
    remember_export(document, "pdf", b"old")
    age(document, TTL + timedelta(seconds=1))

    assert recall_export(document, "pdf") is None


def test_the_scheduler_purges_downloads_nobody_reads_again(user):
    old, fresh = written(user, "Old"), written(user, "Fresh")
    remember_export(old, "pdf", b"old")
    remember_export(fresh, "pdf", b"fresh")
    age(old, TTL + timedelta(seconds=1))

    call_command("expire_sandboxes")

    assert [entry.document for entry in CachedExport.objects.all()] == [fresh]


def test_the_next_download_purges_expired_ones_without_a_scheduler(user):
    old, fresh = written(user, "Old"), written(user, "Fresh")
    remember_export(old, "pdf", b"old")
    age(old, TTL + timedelta(seconds=1))

    remember_export(fresh, "pdf", b"fresh")

    assert [entry.document for entry in CachedExport.objects.all()] == [fresh]


def test_only_the_newest_downloads_are_kept(user, monkeypatch):
    monkeypatch.setattr(authored_export_cache, "MAX_ENTRIES", 2)
    documents = [written(user, name) for name in ("a", "b", "c")]
    for document in documents:
        remember_export(document, "pdf", b"x")

    assert {entry.document for entry in CachedExport.objects.all()} == set(documents[1:])


def test_deleting_a_written_document_deletes_its_downloads(auth_client, user):
    document, other = written(user, "Gone"), written(user, "Kept")
    remember_export(document, "pdf", b"gone")
    remember_export(other, "pdf", b"kept")

    auth_client.post(reverse("authored-delete", args=[document.pk]))

    assert [entry.document for entry in CachedExport.objects.all()] == [other]


def test_a_download_of_a_deleted_document_is_not_kept(user):
    document = written(user)
    AuthoredDocument.objects.filter(pk=document.pk).delete()

    remember_export(document, "pdf", b"late")

    assert not CachedExport.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_deleting_a_document_while_its_download_is_being_kept(user):
    document = written(user)
    kept = threading.Event()
    deleting = threading.Event()

    def download():
        try:
            with transaction.atomic():
                remember_export(document, "pdf", b"racing")
                kept.set()
                deleting.wait(5)
                # Commit only after the deletion has had time to reach the lock.
                threading.Event().wait(0.5)
        finally:
            connection.close()

    thread = threading.Thread(target=download)
    thread.start()
    assert kept.wait(5)
    deleting.set()
    AuthoredDocument.objects.get(pk=document.pk).delete()
    thread.join(5)

    assert not AuthoredDocument.objects.exists()
    assert not CachedExport.objects.exists()
