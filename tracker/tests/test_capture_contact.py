"""The contact person a job ad names, in Danish and English, and nothing that only looks like it."""

import json
import time

import pytest

from tracker.capture.contact import Contact, find_contact, structured_contact
from tracker.capture.extract import extract_posting

from .conftest import POSTINGS


@pytest.mark.parametrize(
    "ad,expected",
    [
        pytest.param(
            "Har du spørgsmål til stillingen, er du velkommen til at kontakte afdelingsleder "
            "Mette Testesen på tlf. 00 11 22 33 eller mette.testesen@firma.example.",
            Contact("Mette Testesen", "mette.testesen@firma.example", "00 11 22 33"),
            id="danish-name-email-phone",
        ),
        pytest.param(
            "## Yderligere oplysninger\n\nYderligere oplysninger om stillingen fås hos "
            "udviklingschef Peter Prøve, tlf. +45 00 11 22 33.\n\nSend din ansøgning til "
            "job@firma.example senest 1. februar.",
            Contact("Peter Prøve", phone="+45 00 11 22 33"),
            id="danish-name-phone",
        ),
        pytest.param(
            "## Kontaktperson\n\nMette Testesen\nTeamleder i Digital Udvikling\n"
            "Tlf.: 0011 2233\nE-mail: mte@firma.example",
            Contact("Mette Testesen", "mte@firma.example", "0011 2233"),
            id="danish-signature-block",
        ),
        pytest.param(
            "Vil du vide mere? Ring til Mette på 00112233 mellem kl. 9 og 11 om torsdagen.",
            Contact(
                "Mette",
                phone="00112233",
                other="Ring til Mette på 00112233 mellem kl. 9 og 11 om torsdagen.",
            ),
            id="danish-first-name-and-hours",
        ),
        pytest.param(
            "Spørgsmål til stillingen kan rettes til teamleder Anne B. Testesen på mobil "
            "00 11 22 33.",
            Contact("Anne B. Testesen", phone="00 11 22 33"),
            id="danish-initial",
        ),
        pytest.param(
            "Questions? Contact Jane Example, Head of Data, at jane.example@harbourline.example.",
            Contact("Jane Example", "jane.example@harbourline.example"),
            id="english-name-email",
        ),
        pytest.param(
            "Feel free to call Jane Example on 00 11 22 33.",
            Contact("Jane Example", phone="00 11 22 33"),
            id="english-name-phone",
        ),
        pytest.param(
            "If you have any questions about the role, please reach out to our Hiring Manager "
            "John Sample on +44 20 7946 0958 or via LinkedIn: "
            "https://www.linkedin.com/in/john-sample-000",
            Contact(
                "John Sample",
                phone="+44 20 7946 0958",
                other="https://www.linkedin.com/in/john-sample-000",
            ),
            id="english-linkedin-profile",
        ),
        pytest.param(
            "**Contact:** [Jane Example](mailto:jane.example@firma.example), tel. "
            "[00 11 22 33](tel:+4500112233)",
            Contact("Jane Example", "jane.example@firma.example", "00 11 22 33"),
            id="markdown-links",
        ),
        pytest.param(
            "Jane Example is our team lead. Feel free to contact her at jane@firma.example.",
            Contact("Jane Example", "jane@firma.example"),
            id="name-in-the-sentence-before",
        ),
        pytest.param(
            "Questions? Contact Jane Example (00 11 22 33) or John Sample "
            "(44 55 66 77, john.sample@firma.example).",
            Contact("Jane Example", phone="00 11 22 33"),
            id="two-people-are-not-mixed",
        ),
        pytest.param(
            "If you have questions, please contact Jane Example.",
            Contact("Jane Example"),
            id="name-only",
        ),
        pytest.param(
            "Har du spørgsmål, så skriv til os på job@firma.example.",
            Contact(email="job@firma.example"),
            id="generic-mailbox-offered-for-questions",
        ),
    ],
)
def test_contact_named_in_the_ad(ad, expected):
    assert find_contact(ad) == expected


@pytest.mark.parametrize(
    "ad",
    [
        pytest.param(
            "We like APIs. You will be in daily contact with customers such as Acme Industries. "
            "Salary 45.000 - 55.000 kr. CVR 12345678.",
            id="no-contact",
        ),
        pytest.param(
            "You will contact Salesforce customers and answer questions from Product Owners.",
            id="duties",
        ),
        pytest.param(
            "Apply now. Send your application to jobs@firma.example. We look forward to it.",
            id="generic-mailbox-for-applications",
        ),
        pytest.param(
            "Please send your application and CV to jane@firma.example before 1 March.",
            id="application-address",
        ),
        pytest.param(
            "We build things.\n\nAcme ApS\nExample Road 1\njobs@firma.example\n+45 00 11 22 33",
            id="company-address",
        ),
        pytest.param(
            "If you have questions about our processing of your personal data, contact "
            "Jane Example at jane@firma.example.",
            id="privacy-notice",
        ),
        pytest.param(
            "For technical problems with the recruitment system, contact support@vendor.example "
            "or call 00 11 22 33.",
            id="technical-support",
        ),
        pytest.param("Questions? Write to noreply@firma.example.", id="noreply"),
        pytest.param(
            "Call for applications. The deadline is 12/01/2027. Reference number 12345678.",
            id="reference-number",
        ),
        pytest.param("", id="empty"),
    ],
)
def test_no_contact_is_invented(ad):
    assert not find_contact(ad)


def test_company_name_is_not_a_person():
    contact = find_contact(
        "Questions? Contact Acme Robotics at hello@acme.example.", "Acme Robotics"
    )

    assert contact == Contact(email="hello@acme.example")


@pytest.mark.parametrize(
    "ad",
    [
        "a" * 50_000 + " contact",
        "contact " + "1 " * 25_000,
        "contact " + "Ab " * 16_000,
        "contact x@" + "a." * 25_000,
        "[" * 50_000,
        "contact\n" * 6_000,
    ],
)
def test_hostile_ad_text_is_read_quickly(ad):
    started = time.monotonic()

    find_contact(ad)

    assert time.monotonic() - started < 5


def page(description, **job):
    data = {"@type": "JobPosting", "title": "Developer", "description": description, **job}
    return (
        '<html><head><script type="application/ld+json">'
        f"{json.dumps(data)}</script></head><body></body></html>"
    )


def test_application_contact_from_structured_data_is_completed_by_the_ad():
    posting = extract_posting(
        page(
            "<p>Questions? Call Jane Example on 00 11 22 33.</p>",
            applicationContact={
                "@type": "ContactPoint",
                "name": "Jane Example",
                "email": "jane@firma.example",
            },
        ),
        "https://firma.example/jobs/1",
    )

    assert posting.contact == Contact("Jane Example", "jane@firma.example", "00 11 22 33")


def test_structured_contact_is_not_mixed_with_another_person():
    posting = extract_posting(
        page(
            "<p>Questions? Call John Sample on 00 11 22 33.</p>",
            applicationContact={"name": "Jane Example", "email": "jane@firma.example"},
        ),
        "https://firma.example/jobs/1",
    )

    assert posting.contact == Contact("Jane Example", "jane@firma.example")


def test_structured_department_or_noreply_is_not_a_contact():
    assert not structured_contact({"name": "HR Department", "email": "noreply@firma.example"})
    assert not structured_contact("Jane Example")


@pytest.mark.parametrize(
    "extra",
    [
        "<footer><p>Questions? Contact us at info@firma.example</p></footer>",
        '<div class="site-footer"><p>Questions? Contact us at info@firma.example</p></div>',
        '<div id="cookie-consent"><p>Questions? Contact us at info@firma.example</p></div>',
    ],
)
def test_footer_and_cookie_banner_are_not_searched(extra):
    content = f"<html><body><main><h1>Developer</h1><p>Build APIs.</p>{extra}</main></body></html>"

    posting = extract_posting(content, "https://firma.example/jobs/1")

    assert not posting.contact


@pytest.mark.parametrize(
    "fixture,url,expected",
    [
        (
            "teamtailor.html",
            "https://career.harbourline.example/jobs/1000001-senior-data-engineer",
            Contact("Jane Example", "jane.example@harbourline.example", "00 11 22 33"),
        ),
        (
            "jobindex.html",
            "https://www.jobindex.dk/vis-job/h1000001",
            Contact(
                "Karen Prøve",
                "karen.proeve@tidewater-imaging.example",
                "00 44 55 66",
                "Kontakt udviklingschef Karen Prøve på tlf. 00 44 55 66 mellem kl. 9 og 12 "
                "eller på karen.proeve@tidewater-imaging.example.",
            ),
        ),
        (
            "linkedin-www.html",
            "https://www.linkedin.com/jobs/view/1234567890/",
            Contact(email="jobs@lindholm-analytics.example"),
        ),
        # The address in this page's footer block is not offered as a contact.
        ("emply.html", "https://tidewaterimaging.career.emply.example/ad/1", Contact()),
    ],
)
def test_contacts_in_the_sample_postings(fixture, url, expected):
    posting = extract_posting((POSTINGS / fixture).read_bytes(), url)

    assert posting.contact == expected
