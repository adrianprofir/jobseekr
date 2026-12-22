"""The same job is not tracked twice by accident."""

import threading

import pytest
from django.db import connection
from django.test import Client
from django.urls import reverse

from tracker.duplicates import SAME_LINK, SAME_ROLE, posting_key, title_key
from tracker.forms import ApplicationForm
from tracker.models import Application, Company

from .conftest import make_pdf

pytestmark = pytest.mark.django_db

URL = "https://careers.example/jobs/42"


@pytest.mark.parametrize(
    "one, other",
    [
        (URL, URL + "/"),
        (URL, "HTTP://WWW.Careers.Example/jobs/42"),
        (URL, "https://careers.example:443/jobs/42"),
        (URL, URL + "#apply"),
        (URL, URL + "?utm_source=a&utm_medium=b&gclid=1&fbclid=2"),
        (URL, URL + "?refId=abc&trackingId=def&gh_src=ghi&source=LinkedIn"),
        (URL + "?id=7&lang=da", URL + "?lang=da&utm_campaign=x&id=7"),
        (
            "https://www.linkedin.com/jobs/view/1234567890/",
            "https://dk.linkedin.com/jobs/view/senior-engineer-at-example-1234567890?trk=x",
        ),
        (
            "https://www.linkedin.com/jobs/view/1234567890/",
            "https://www.linkedin.com/jobs/search/?currentJobId=1234567890&keywords=python",
        ),
        (
            "https://dk.indeed.com/viewjob?jk=0123456789abcdef",
            "https://dk.indeed.com/jobs?q=python&vjk=0123456789abcdef",
        ),
    ],
)
def test_links_to_the_same_posting(one, other):
    assert posting_key(one) == posting_key(other)


@pytest.mark.parametrize(
    "one, other",
    [
        (URL, "https://careers.example/jobs/43"),
        (URL, "https://jobs.other.example/jobs/42"),
        (URL, URL + "?gh_jid=7"),
        (URL + "?ref=A1", URL + "?ref=B2"),
        (
            "https://www.linkedin.com/jobs/search/?currentJobId=111",
            "https://www.linkedin.com/jobs/search/?currentJobId=222",
        ),
        (
            "https://dk.indeed.com/viewjob?jk=0123456789abcdef",
            "https://dk.indeed.com/viewjob?jk=fedcba9876543210",
        ),
        ("https://careers.example/#/jobs/1", "https://careers.example/#/jobs/2"),
    ],
)
def test_links_to_different_postings(one, other):
    assert posting_key(one) != posting_key(other)


def test_titles_ignore_case_spacing_and_punctuation():
    assert {
        title_key(title)
        for title in ["Front-end Developer", "  frontend   developer ", "Front End Developer."]
    } == {"frontenddeveloper"}
    assert len({title_key(t) for t in ["C Developer", "C# Developer", "C++ Developer"]}) == 3


@pytest.fixture
def tracked(user):
    company = Company.objects.create(owner=user, name="Nordlys Energy")
    return Application.objects.create(
        owner=user,
        company=company,
        role_title="Backend Engineer",
        posting_url=URL,
        status="applied",
        date_applied="2026-10-05",
    )


def values(**changes):
    return {
        "company_name": "Fjordsoft",
        "role_title": "Data Engineer",
        "status": "applied",
        "location": "Aarhus",
        **changes,
    }


def create(client, **changes):
    return client.post(reverse("application-create"), values(**changes))


def edit(client, application, **changes):
    return client.post(reverse("application-edit", args=[application.pk]), values(**changes))


@pytest.mark.parametrize(
    "changes, reason",
    [
        ({"posting_url": "http://www.careers.example/jobs/42/?utm_source=x"}, SAME_LINK),
        ({"company_name": " nordlys  ENERGY", "role_title": "back-end engineer."}, SAME_ROLE),
        (
            {
                "posting_url": URL,
                "company_name": "Nordlys Energy",
                "role_title": "Backend engineer",
            },
            f"{SAME_LINK} and {SAME_ROLE}",
        ),
    ],
)
def test_a_likely_duplicate_is_not_saved_without_asking(auth_client, tracked, changes, reason):
    response = create(auth_client, **changes)

    assert response.status_code == 200
    assert Application.objects.count() == 1
    assert Company.objects.count() == 1
    assert response.context["duplicates"] == [tracked]
    page = response.content.decode()
    assert "Not saved yet." in page
    assert f'href="{tracked.get_absolute_url()}"' in page
    assert "Backend Engineer at Nordlys Energy" in page
    assert "Applied 5 Oct 2026" in page
    assert reason in page
    assert f'name="save_anyway" value="{tracked.pk}"' in page
    # What was typed is still there.
    assert response.context["form"]["location"].value() == "Aarhus"
    for name, value in changes.items():
        assert response.context["form"][name].value() == value


@pytest.mark.parametrize(
    "changes",
    [
        {"company_name": "Nordlys Energy"},
        {"role_title": "Backend Engineer"},
        {"posting_url": "https://careers.example/jobs/43"},
    ],
)
def test_a_different_job_is_saved_straight_away(auth_client, tracked, changes):
    assert create(auth_client, **changes).status_code == 302
    assert Application.objects.count() == 2


def test_save_anyway_saves_the_duplicate(auth_client, tracked):
    response = create(auth_client, posting_url=URL, save_anyway=str(tracked.pk))

    assert response.status_code == 302
    assert Application.objects.count() == 2


def test_save_anyway_asks_again_about_a_match_it_did_not_show(auth_client, user, tracked):
    second = Application.objects.create(
        owner=user,
        company=Company.objects.create(owner=user, name="Fjordsoft"),
        role_title="Data Engineer",
    )

    # The user was asked about the link, then changed the form to match another one too.
    response = create(auth_client, posting_url=URL, save_anyway=str(tracked.pk))

    assert response.status_code == 200
    assert Application.objects.count() == 2
    assert set(response.context["duplicates"]) == {tracked, second}


def test_chosen_files_are_named_because_they_have_to_be_chosen_again(auth_client, tracked):
    response = create(auth_client, posting_url=URL, new_cv=make_pdf("my-cv.pdf"))

    assert response.context["dropped_files"] == ["my-cv.pdf"]
    assert "Choose my-cv.pdf again before saving" in response.content.decode()


def test_editing_an_application_does_not_match_itself(auth_client, tracked):
    response = edit(
        auth_client,
        tracked,
        posting_url=URL,
        company_name="Nordlys Energy",
        role_title="backend engineer",
    )

    assert response.status_code == 302


def test_editing_into_a_duplicate_asks_first(auth_client, user, tracked):
    other = Application.objects.create(
        owner=user,
        company=Company.objects.create(owner=user, name="Fjordsoft"),
        role_title="Data Engineer",
    )
    changes = {"company_name": "Nordlys Energy", "role_title": "Backend Engineer"}

    response = edit(auth_client, other, **changes)

    assert response.status_code == 200
    assert response.context["duplicates"] == [tracked]
    other.refresh_from_db()
    assert other.role_title == "Data Engineer"
    assert not other.events.exists()

    assert edit(auth_client, other, **changes, save_anyway=str(tracked.pk)).status_code == 302
    other.refresh_from_db()
    assert other.role_title == "Backend Engineer"


def test_an_accepted_duplicate_can_be_edited_without_being_asked_again(auth_client, user, tracked):
    again = Application.objects.create(
        owner=user, company=tracked.company, role_title=tracked.role_title, posting_url=URL
    )

    response = edit(
        auth_client,
        again,
        posting_url=URL + "?utm_source=mail",
        company_name="Nordlys Energy",
        role_title="Backend Engineer",
        location="Odense",
    )

    assert response.status_code == 302


def test_another_accounts_applications_are_never_matched(client, django_user_model, tracked):
    other = django_user_model.objects.create_user(username="sam", password="another horse 42")
    client.force_login(other)

    response = create(
        client, posting_url=URL, company_name="Nordlys Energy", role_title="Backend Engineer"
    )

    assert response.status_code == 302
    theirs = Application.objects.get(owner=other)
    # Nor by editing, or by confirming with someone else's ID.
    response = edit(client, theirs, posting_url=URL, company_name="Nordlys Energy")
    assert response.status_code == 302


def test_fetching_warns_about_the_same_company_and_role(auth_client, tracked, serve_posting):
    serve_posting("not-a-posting.html")

    response = auth_client.post(
        reverse("application-create"),
        values(
            fetch="1",
            posting_url="https://careers.example/jobs/99",
            company_name="Nordlys Energy",
            role_title="Backend Engineer",
        ),
    )

    assert response.context["capture"].duplicates == [tracked]
    assert "You may already track this job:" in response.content.decode()


# Real transactions, so that the second request can run while the first is still saving.
@pytest.mark.django_db(transaction=True)
def test_a_double_submit_saves_only_once(user, monkeypatch):
    saving, release = threading.Event(), threading.Event()
    original_save = ApplicationForm.save

    def slow_save(form, *args, **kwargs):
        saving.set()
        release.wait(timeout=10)
        return original_save(form, *args, **kwargs)

    monkeypatch.setattr(ApplicationForm, "save", slow_save)
    clients = [Client(), Client()]
    for client in clients:
        client.force_login(user)
    statuses = []

    def submit(client):
        try:
            statuses.append(create(client).status_code)
        finally:
            connection.close()

    first, second = (threading.Thread(target=submit, args=[client]) for client in clients)
    first.start()
    assert saving.wait(timeout=10)
    second.start()
    # It has to wait for the first one rather than finish beside it.
    second.join(timeout=1)
    assert second.is_alive()
    release.set()
    first.join(timeout=10)
    second.join(timeout=10)

    assert sorted(statuses) == [200, 302]
    assert Application.objects.count() == 1
