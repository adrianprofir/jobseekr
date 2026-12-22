"""Migrations that carry existing data along, such as 0004_assign_existing_data_owner."""

import pytest
from django.core.management import CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from tracker.models import Application

BEFORE_OWNERS = [("tracker", "0002_posting_text_and_follow_up_events")]


@pytest.fixture
def migrate(transactional_db):
    """Migrate the tracker app to a target and return the models as they were then."""

    def run(target):
        executor = MigrationExecutor(connection)
        executor.migrate(target)
        other_apps = [node for node in executor.loader.graph.leaf_nodes() if node[0] != "tracker"]
        return executor.loader.project_state([*target, *other_apps]).apps

    yield run

    # Leave the schema as the rest of the suite expects it, even after a failed run.
    executor = MigrationExecutor(connection)
    leaves = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate(leaves)
    except CommandError:
        with connection.cursor() as cursor:
            cursor.execute(
                "TRUNCATE tracker_applicationevent, tracker_application, "
                "tracker_document, tracker_company CASCADE"
            )
        executor.migrate(leaves)
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "TRUNCATE tracker_applicationevent, tracker_authoreddocument, "
            "tracker_exportstyletemplate, tracker_attachment, tracker_application, "
            "tracker_document, tracker_company CASCADE"
        )


def latest(migrate):
    return migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())


def create_old_data(apps):
    """One of everything, as the single-user tracker stored it."""
    company = apps.get_model("tracker", "Company").objects.create(name="Nordlys Energy")
    document = apps.get_model("tracker", "Document").objects.create(
        kind="cv", label="CV", file="documents/2026/10/cv.pdf", original_filename="cv.pdf"
    )
    application = apps.get_model("tracker", "Application").objects.create(
        company=company, role_title="Data Engineer", cv=document
    )
    application.events.create(kind="created")


def test_existing_data_goes_to_the_only_account(migrate, caplog):
    caplog.set_level("INFO", logger="tracker.migrations")
    old = migrate(BEFORE_OWNERS)
    owner = old.get_model("auth", "User").objects.create(username="me")
    create_old_data(old)

    new = latest(migrate)

    for name in ["Company", "Document", "Application"]:
        assert list(new.get_model("tracker", name).objects.values_list("owner", flat=True)) == [
            owner.pk
        ]
    assert "to account 'me': company 1, document 1, application 1" in caplog.text


def test_a_fresh_database_needs_no_account(migrate):
    migrate(BEFORE_OWNERS)

    new = latest(migrate)

    assert not new.get_model("auth", "User").objects.exists()


def test_existing_data_without_an_account_stops_the_migration(migrate):
    create_old_data(migrate(BEFORE_OWNERS))

    with pytest.raises(CommandError, match="has data but no account to own it"):
        latest(migrate)


def test_existing_data_with_several_accounts_stops_the_migration(migrate):
    old = migrate(BEFORE_OWNERS)
    users = old.get_model("auth", "User").objects
    users.create(username="me")
    users.create(username="sam")
    create_old_data(old)

    with pytest.raises(CommandError, match=r"there are 2 accounts \(me, sam\)\. Set EXISTING_DAT"):
        latest(migrate)


def test_existing_data_owner_picks_the_account(migrate, monkeypatch):
    monkeypatch.setenv("EXISTING_DATA_OWNER", "sam")
    old = migrate(BEFORE_OWNERS)
    users = old.get_model("auth", "User").objects
    users.create(username="me")
    sam = users.create(username="sam")
    create_old_data(old)

    new = latest(migrate)

    assert new.get_model("tracker", "Application").objects.get().owner_id == sam.pk


def test_existing_data_owner_must_name_an_account(migrate, monkeypatch):
    monkeypatch.setenv("EXISTING_DATA_OWNER", "nobody")
    old = migrate(BEFORE_OWNERS)
    old.get_model("auth", "User").objects.create(username="me")
    create_old_data(old)

    with pytest.raises(CommandError, match="EXISTING_DATA_OWNER is 'nobody', but there is no"):
        latest(migrate)


def test_written_document_bodies_lose_their_crlf_line_endings(migrate):
    apps = migrate([("tracker", "0008_authored_sent_format")])
    user = apps.get_model("auth", "User").objects.create(username="writer")
    authored = apps.get_model("tracker", "AuthoredDocument")
    old = authored.objects.create(owner=user, kind="cv", name="Old", body="# A\r\n\r\n- one\r\n")
    mixed = authored.objects.create(owner=user, kind="cv", name="Mixed", body="a\rb\r\nc\nd")

    apps = migrate([("tracker", "0009_authored_body_newlines")])
    authored = apps.get_model("tracker", "AuthoredDocument")

    assert authored.objects.get(pk=old.pk).body == "# A\n\n- one\n"
    assert authored.objects.get(pk=mixed.pk).body == "a\nb\nc\nd"


def test_cv_and_letter_already_sent_are_listed_as_files(migrate):
    apps = migrate([("tracker", "0010_export_style_map")])
    owner = apps.get_model("auth", "User").objects.create(username="me")
    company = apps.get_model("tracker", "Company").objects.create(owner=owner, name="Acme")
    documents = {
        kind: apps.get_model("tracker", "Document").objects.create(
            owner=owner, kind=kind, label=kind, file=f"{kind}.pdf", original_filename=f"{kind}.pdf"
        )
        for kind in ("cv", "cover_letter")
    }
    pk = (
        apps.get_model("tracker", "Application")
        .objects.create(owner=owner, company=company, role_title="Engineer", **documents)
        .pk
    )

    latest(migrate)

    application = Application.objects.get(pk=pk)
    assert [document.pk for document in application.files()] == [
        documents["cv"].pk,
        documents["cover_letter"].pk,
    ]
    assert not application.attachments.exists()


def test_files_of_the_old_export_cache_are_deleted(migrate, monkeypatch, tmp_path):
    folder = tmp_path / ".export-cache"
    folder.mkdir()
    (folder / "594d02f2acaed5303ea137be040be3ea.djcache").write_bytes(b"an export")
    (folder / "tmpab12_cd3").write_bytes(b"half an export")
    monkeypatch.setenv("AUTHORED_EXPORT_CACHE_DIR", str(folder))
    migrate([("tracker", "0012_cachedexport")])

    latest(migrate)

    assert not folder.exists()
