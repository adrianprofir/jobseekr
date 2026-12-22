"""Paste a posting link, review the pre-filled form, save."""

import pytest
from django.urls import reverse
from django.utils import timezone

from tracker.models import Application, Company

pytestmark = pytest.mark.django_db

LINKEDIN = (
    "https://dk.linkedin.com/jobs/view/senior-python-engineer-at-lindholm-analytics-1234567890"
)


def field_value(page, name):
    """The value attribute or text the form renders for a field."""
    import re

    if match := re.search(rf'<textarea name="{name}"[^>]*>\s*(.*?)</textarea>', page, re.S):
        return match[1]
    if match := re.search(rf'<input[^>]*name="{name}"[^>]*value="([^"]*)"', page):
        return match[1]
    if match := re.search(rf'<select name="{name}".*?</select>', page, re.S):
        selected = re.search(r'<option value="([^"]*)" selected', match[0])
        return selected[1] if selected else ""
    return None


def test_quick_add_prefills_the_form_from_the_posting(auth_client, serve_posting):
    requested = serve_posting("linkedin-dk.html")

    response = auth_client.get(reverse("application-create"), {"url": LINKEDIN})
    page = response.content.decode()

    assert requested == [LINKEDIN]
    assert "Filled in from the posting:" in page
    assert "role, company, location, source, a copy of the ad" in page
    assert field_value(page, "posting_url") == LINKEDIN
    assert field_value(page, "role_title") == "Senior Python Engineer"
    assert field_value(page, "company_name") == "Lindholm Analytics"
    assert field_value(page, "location") == "Aarhus"
    assert field_value(page, "source") == "LinkedIn"
    assert "Are you a Senior Python Engineer" in field_value(page, "posting_markdown")
    # Nothing is saved until the form is submitted.
    assert not Application.objects.exists()
    assert not Company.objects.exists()


def test_reviewed_form_saves_the_ad_copy(auth_client, serve_posting):
    serve_posting("thehub.html")
    page = auth_client.get(
        reverse("application-create"), {"url": "https://thehub.io/jobs/0123456789abcdef01234567"}
    ).content.decode()

    response = auth_client.post(
        reverse("application-create"),
        {
            "posting_url": field_value(page, "posting_url"),
            "company_name": field_value(page, "company_name"),
            "role_title": "Founding Backend Engineer",  # the user corrected the title
            "location": field_value(page, "location"),
            "source": field_value(page, "source"),
            "status": "applied",
            "posting_markdown": field_value(page, "posting_markdown"),
        },
    )

    application = Application.objects.get()
    assert response.status_code == 302
    assert application.role_title == "Founding Backend Engineer"
    assert application.company.name == "Kestrel Sports"
    assert application.source == "The Hub"
    assert "Kestrel Sports is building the sports and community layer" in application.posting_text
    assert "Kestrel Sports is building" in application.posting_markdown
    assert application.posting_text_saved_at is not None


def test_captured_company_uses_the_existing_spelling(auth_client, user, serve_posting):
    Company.objects.create(owner=user, name="LINDHOLM ANALYTICS")
    serve_posting("linkedin-dk.html")

    page = auth_client.get(reverse("application-create"), {"url": LINKEDIN}).content.decode()

    assert field_value(page, "company_name") == "LINDHOLM ANALYTICS"


def test_failed_fetch_explains_and_leaves_manual_entry(auth_client):
    # The autouse no_network fixture makes every fetch fail.
    page = auth_client.get(
        reverse("application-create"), {"url": "https://jobs.example/42"}
    ).content.decode()

    assert "Could not fill in the form from the link." in page
    assert "Network access is disabled in tests." in page
    assert "paste the ad into" in page
    assert field_value(page, "posting_url") == "https://jobs.example/42"

    response = auth_client.post(
        reverse("application-create"),
        {
            "posting_url": "https://jobs.example/42",
            "company_name": "Initech",
            "role_title": "Developer",
            "status": "applied",
            "posting_markdown": "Pasted by hand.",
        },
    )
    assert response.status_code == 302
    application = Application.objects.get()
    assert application.posting_text == "Pasted by hand."


def test_page_without_job_details_says_so(auth_client, serve_posting):
    serve_posting("not-a-posting.html")

    page = auth_client.get(
        reverse("application-create"), {"url": "https://app.example/jobs/1"}
    ).content.decode()

    assert "no job details were found on it" in page


def test_invalid_url_is_not_fetched(auth_client, serve_posting):
    requested = serve_posting("linkedin-dk.html")

    page = auth_client.get(reverse("application-create"), {"url": "not a url"}).content.decode()

    assert requested == []
    assert "Enter a valid web address to fetch." in page


def test_copied_search_link_is_turned_into_the_posting_link(auth_client, serve_posting):
    requested = serve_posting("linkedin-www.html")

    page = auth_client.get(
        reverse("application-create"),
        {"url": "https://www.linkedin.com/jobs/collections/recommended/?currentJobId=1234567890"},
    ).content.decode()

    assert requested == ["https://www.linkedin.com/jobs/view/1234567890/"]
    assert field_value(page, "posting_url") == "https://www.linkedin.com/jobs/view/1234567890/"


def test_already_tracked_posting_is_flagged(auth_client, serve_posting, application):
    serve_posting("linkedin-dk.html")

    page = auth_client.get(
        reverse("application-create"), {"url": application.posting_url + "/"}
    ).content.decode()

    assert "You may already track this job:" in page
    assert application.get_absolute_url() in page


def test_fetch_button_keeps_typed_values_and_fills_the_rest(auth_client, serve_posting):
    serve_posting("linkedin-dk.html")

    response = auth_client.post(
        reverse("application-create"),
        {
            "fetch": "1",
            "posting_url": LINKEDIN,
            "company_name": "Lindholm Analytics ApS",
            "role_title": "",
            "status": "interviewing",
            "notes": "Referred by a friend",
        },
    )
    page = response.content.decode()

    assert response.status_code == 200
    assert not Application.objects.exists()
    assert field_value(page, "company_name") == "Lindholm Analytics ApS"
    assert field_value(page, "role_title") == "Senior Python Engineer"
    assert field_value(page, "status") == "interviewing"
    assert field_value(page, "notes") == "Referred by a friend"
    assert "Filled in from the posting:</strong> role, location, source, a copy of the ad" in page
    # No validation errors for the fields that are still empty.
    assert "This field is required" not in page


def test_fetch_button_asks_to_choose_files_again(auth_client, serve_posting):
    from .conftest import make_pdf

    serve_posting("thehub.html")
    page = auth_client.post(
        reverse("application-create"),
        {"fetch": "1", "posting_url": "https://thehub.io/jobs/1", "new_cv": make_pdf()},
    ).content.decode()

    assert "Choose the documents to upload again" in page


def test_edit_fetch_fills_only_empty_fields_of_an_existing_application(
    auth_client, serve_posting, application
):
    serve_posting("linkedin-dk.html")
    application.posting_url = LINKEDIN
    application.save()

    page = auth_client.get(
        reverse("application-edit", args=[application.pk]), {"fetch": "1"}
    ).content.decode()

    assert field_value(page, "role_title") == "Backend Engineer"
    assert field_value(page, "company_name") == "Acme"
    assert field_value(page, "location") == "Aarhus"
    assert "Are you a Senior Python Engineer" in field_value(page, "posting_markdown")
    assert "You already track this posting" not in page
    application.refresh_from_db()
    assert application.posting_markdown == ""


def test_get_fetch_replaces_existing_ad_copy(auth_client, serve_posting, application):
    serve_posting("linkedin-dk.html")
    application.posting_url = LINKEDIN
    application.posting_markdown = "Old ad copy"
    application.posting_text = "Old ad copy"
    application.save()

    page = auth_client.get(
        reverse("application-edit", args=[application.pk]), {"fetch": "1"}
    ).content.decode()

    assert "Old ad copy" not in field_value(page, "posting_markdown")
    assert "Senior Python Engineer" in field_value(page, "posting_markdown")


def test_post_fetch_keeps_existing_ad_copy(auth_client, serve_posting, application):
    serve_posting("linkedin-dk.html")
    application.posting_url = LINKEDIN
    application.posting_markdown = "Old ad copy"
    application.posting_text = "Old ad copy"
    application.save()

    page = auth_client.post(
        reverse("application-edit", args=[application.pk]),
        {
            "fetch": "1",
            "posting_url": LINKEDIN,
            "company_name": "Acme",
            "role_title": application.role_title,
            "status": application.status,
            "posting_markdown": "Old ad copy",
        },
    ).content.decode()

    assert field_value(page, "posting_markdown") == "Old ad copy"


def test_unrelated_edit_keeps_very_long_posting_copy(auth_client, application):
    long_copy = "x" * 60_000
    application.posting_markdown = long_copy
    application.posting_text = long_copy
    application.save()
    auth_client.post(
        reverse("application-edit", args=[application.pk]),
        {
            "posting_url": application.posting_url,
            "company_name": "Acme",
            "role_title": application.role_title,
            "status": application.status,
            "posting_markdown": long_copy,
            "notes": "Only notes changed",
        },
    )

    application.refresh_from_db()
    assert len(application.posting_markdown) == 60_000
    assert application.notes == "Only notes changed"


def test_rich_paste_field_is_wired_on_the_form(auth_client, application):
    page = auth_client.get(reverse("application-edit", args=[application.pk])).content.decode()

    assert "data-posting-paste-html" in page


def test_rich_paste_converts_html_on_save(auth_client, application):
    auth_client.post(
        reverse("application-edit", args=[application.pk]),
        {
            "posting_url": application.posting_url,
            "company_name": "Acme",
            "role_title": application.role_title,
            "status": application.status,
            "posting_markdown": "",
            "posting_paste_html": "<p><strong>Senior</strong> engineer</p>",
        },
    )

    application.refresh_from_db()
    assert "**Senior**" in application.posting_markdown
    assert "engineer" in application.posting_markdown


def test_editing_the_ad_copy_is_recorded(auth_client, application):
    data = {
        "posting_url": application.posting_url,
        "company_name": "Acme",
        "role_title": application.role_title,
        "status": application.status,
        "posting_markdown": "We are hiring.",
    }
    auth_client.post(reverse("application-edit", args=[application.pk]), data)

    application.refresh_from_db()
    assert application.posting_text == "We are hiring."
    assert application.posting_text_saved_at <= timezone.now()
    assert application.events.first().message == "Changed copy of the job ad."


def test_detail_shows_the_saved_ad(auth_client, application):
    application.posting_markdown = "Line one\n\nLine two"
    application.posting_text = "Line one Line two"
    application.posting_text_saved_at = timezone.now()
    application.save()

    page = auth_client.get(application.get_absolute_url()).content.decode()

    assert "Show the saved copy" in page
    assert "Line one" in page
    assert "Line two" in page


def test_detail_offers_to_fetch_a_missing_ad_copy(auth_client, application):
    page = auth_client.get(application.get_absolute_url()).content.decode()

    assert reverse("application-edit", args=[application.pk]) + "?fetch=1" in page


def test_enter_in_a_field_saves_instead_of_fetching(auth_client):
    page = auth_client.get(reverse("application-create")).content.decode()
    form = page[page.index('<form method="post"') :]

    # The first submit button is the form's default for implicit submission.
    first_button = form[form.index("<button") : form.index("</button>")]
    assert 'name="fetch"' not in first_button


def test_blocked_job_board_still_fills_in_the_source(auth_client):
    page = auth_client.get(
        reverse("application-create"), {"url": "https://dk.indeed.com/viewjob?jk=0123456789abcdef"}
    ).content.decode()

    assert "Could not fill in the form from the link." in page
    assert field_value(page, "source") == "Indeed"


# A real transaction per request, so the test can see whether the view opened one.
@pytest.mark.django_db(transaction=True)
def test_fetching_for_an_edit_holds_no_database_transaction(auth_client, monkeypatch, application):
    from django.db import connection

    from tracker.capture import CaptureResult

    seen = []

    def capture(url):
        seen.append(connection.in_atomic_block)
        return CaptureResult(url=url, error="offline")

    monkeypatch.setattr("tracker.views.capture_posting", capture)
    auth_client.get(reverse("application-edit", args=[application.pk]), {"fetch": "1"})
    auth_client.post(
        reverse("application-edit", args=[application.pk]),
        {"fetch": "1", "posting_url": application.posting_url},
    )

    assert seen == [False, False]


TEAMTAILOR = "https://career.harbourline.example/jobs/1000001-senior-data-engineer"
PASTED_AD = (
    "We are hiring.\n\nHar du spørgsmål, så kontakt Mette Testesen på tlf. 00 11 22 33 "
    "eller mette.testesen@firma.example."
)


def test_captured_contact_fills_the_form_and_is_saved(auth_client, serve_posting):
    serve_posting("teamtailor.html")

    page = auth_client.get(reverse("application-create"), {"url": TEAMTAILOR}).content.decode()

    assert "contact person, contact email, contact phone" in page
    assert field_value(page, "contact_name") == "Jane Example"
    assert field_value(page, "contact_email") == "jane.example@harbourline.example"
    assert field_value(page, "contact_phone") == "00 11 22 33"

    response = auth_client.post(
        reverse("application-create"),
        {
            "company_name": "Harbourline Systems",
            "role_title": "Senior Data Engineer",
            "status": "applied",
            "contact_name": "Jane Example",
            "contact_phone": "00 11 22 33",
            "contact_other": "https://www.linkedin.com/in/jane-example-000",
        },
    )
    application = Application.objects.get()
    assert response.status_code == 302
    assert application.contact_phone == "00 11 22 33"
    detail = auth_client.get(application.get_absolute_url()).content.decode()
    assert 'href="tel:00112233"' in detail
    assert 'href="https://www.linkedin.com/in/jane-example-000"' in detail


def test_captured_contact_fills_only_empty_fields(auth_client, serve_posting, application):
    serve_posting("teamtailor.html")
    application.contact_name = "Jane Example"
    application.contact_phone = "44 55 66 77"
    application.posting_url = TEAMTAILOR
    application.save()

    page = auth_client.get(
        reverse("application-edit", args=[application.pk]), {"fetch": "1"}
    ).content.decode()

    assert field_value(page, "contact_name") == "Jane Example"
    assert field_value(page, "contact_phone") == "44 55 66 77"
    assert field_value(page, "contact_email") == "jane.example@harbourline.example"
    assert "contact person" not in page.split("Filled in from the posting:")[1].split("</p>")[0]


def test_another_persons_details_are_not_added_to_a_typed_contact(auth_client, serve_posting):
    serve_posting("teamtailor.html")

    page = auth_client.post(
        reverse("application-create"),
        {"fetch": "1", "posting_url": TEAMTAILOR, "contact_name": "John Sample"},
    ).content.decode()

    assert field_value(page, "contact_name") == "John Sample"
    assert field_value(page, "contact_email") in ("", None)
    assert field_value(page, "contact_phone") in ("", None)


@pytest.mark.parametrize("button", ["read_ad", "fetch"])
def test_pasted_ad_fills_in_the_contact(auth_client, button):
    response = auth_client.post(
        reverse("application-create"), {button: "1", "posting_markdown": PASTED_AD}
    )
    page = response.content.decode()

    assert response.status_code == 200
    assert not Application.objects.exists()
    filled = "contact person, contact email, contact phone"
    assert f"Filled in from the pasted ad:</strong> {filled}" in page
    assert field_value(page, "contact_name") == "Mette Testesen"
    assert field_value(page, "contact_email") == "mette.testesen@firma.example"
    assert field_value(page, "contact_phone") == "00 11 22 33"


def test_rich_paste_is_read_and_shown_as_markdown(auth_client, application):
    page = auth_client.post(
        reverse("application-edit", args=[application.pk]),
        {
            "read_ad": "1",
            "posting_markdown": "Questions? Contact Jane Example",
            "posting_paste_html": (
                "<p><strong>Questions?</strong> Contact "
                '<a href="mailto:jane@firma.example">Jane Example</a></p>'
            ),
        },
    ).content.decode()

    assert field_value(page, "contact_name") == "Jane Example"
    assert field_value(page, "contact_email") == "jane@firma.example"
    assert field_value(page, "posting_markdown").startswith("**Questions?**")
    application.refresh_from_db()
    assert application.contact_name == ""


def test_pasted_ad_names_the_contact_when_the_link_cannot_be_read(auth_client):
    page = auth_client.post(
        reverse("application-create"),
        {"fetch": "1", "posting_url": "https://jobs.example/42", "posting_markdown": PASTED_AD},
    ).content.decode()

    assert "Could not fill in the form from the link." in page
    assert "Filled in from the pasted ad:" in page
    assert field_value(page, "contact_name") == "Mette Testesen"


@pytest.mark.parametrize(
    "ad,message",
    [
        ("", "Paste the ad into"),
        ("We are hiring developers.", "The ad names no contact person"),
    ],
)
def test_pasted_ad_without_a_contact_says_so(auth_client, ad, message):
    page = auth_client.post(
        reverse("application-create"), {"read_ad": "1", "posting_markdown": ad}
    ).content.decode()

    assert message in page
    assert field_value(page, "contact_name") in ("", None)
