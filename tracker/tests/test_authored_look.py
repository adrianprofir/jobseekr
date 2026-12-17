"""The look of Word and PDF exports: Markdown structure, templates and the style page."""

import io
import shutil
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from tracker.authored_export import export_markdown_to_docx
from tracker.authored_reference import open_prepared_reference
from tracker.authored_styles import TemplateError, guess_roles, read_template, w
from tracker.models import AuthoredDocument, ExportStyleTemplate
from tracker.tests.word_template import word_template

pytestmark = pytest.mark.django_db
needs_pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc is required")

CV = """# Jane Example
**Operations Lead | Planning**
Aarhus | +45 12 34 56 78 | jane@example.com

---

## Experience

### Operations Lead
**Example Freight** | 2020 - 2024
- Saved $1M, then $2M.
  - Nested item.

### Analyst

#### Sample Municipality

Wrote reports for twelve departments.

## Skills

**Software:** Python and SQL

| Language | Level |
| --- | --- |
| Danish | Native |
"""

LETTER = """# Jane Example

jane@example.com

17 December 2026

Dear hiring manager,

I am applying for the role. I have done this work before.

- Available in March

Kind regards,
Jane Example
"""


def paragraphs(docx):
    """(style name, text) of every paragraph in the exported document."""
    with zipfile.ZipFile(io.BytesIO(docx)) as archive:
        document = ET.fromstring(archive.read("word/document.xml"))
        styles = ET.fromstring(archive.read("word/styles.xml"))
    names = {s.get(w("styleId")): s.find(w("name")).get(w("val")) for s in styles.iter(w("style"))}
    result = []
    for paragraph in document.iter(w("p")):
        style = paragraph.find(f"{w('pPr')}/{w('pStyle')}")
        text = "".join(
            "\n" if e.tag == w("br") else e.text or ""
            for e in paragraph.iter()
            if e.tag in (w("t"), w("br"))
        )
        result.append((names.get(style.get(w("val"))) if style is not None else None, text))
    return result


def style_properties(docx, name):
    """Every attribute of a style as {"run.sz.val": "44"}."""
    with zipfile.ZipFile(io.BytesIO(docx)) as archive:
        styles = ET.fromstring(archive.read("word/styles.xml"))
    style = next(
        s for s in styles.iter(w("style")) if s.find(w("name")).get(w("val")).lower() == name
    )
    properties = {}
    for part, tag in (("paragraph", "pPr"), ("run", "rPr")):
        found = style.find(w(tag))
        for element in found if found is not None else ():
            key = f"{part}.{element.tag.rpartition('}')[2]}"
            properties[key] = ""
            for attribute, val in element.attrib.items():
                properties[f"{key}.{attribute.rpartition('}')[2]}"] = val
    return properties


def save_template(user, content=None, **fields):
    template = ExportStyleTemplate(owner=user, original_filename="cv.docx", **fields)
    template.file.save("cv.docx", ContentFile(content or word_template()), save=True)
    return template


def names_of(template, roles):
    return {role: template.get(key).style_name if key else "" for role, key in roles.items()}


@needs_pandoc
def test_cv_markdown_gets_cv_styles(user):
    assert paragraphs(export_markdown_to_docx(CV, owner=user)) == [
        ("Title", "Jane Example"),
        ("Subtitle", "Operations Lead | Planning"),
        ("Contact Details", "Aarhus | +45 12 34 56 78 | jane@example.com"),
        ("Heading 1", "Experience"),
        ("Heading 2", "Operations Lead"),
        ("Heading 3", "Example Freight | 2020 - 2024"),
        ("List Paragraph", "Saved $1M, then $2M."),
        ("List Paragraph", "Nested item."),
        ("Heading 2", "Analyst"),
        ("Heading 3", "Sample Municipality"),
        ("First Paragraph", "Wrote reports for twelve departments."),
        ("Heading 1", "Skills"),
        ("First Paragraph", "Software: Python and SQL"),
        ("Table Heading", "Language"),
        ("Table Heading", "Level"),
        ("Compact", "Danish"),
        ("Compact", "Native"),
    ]


@needs_pandoc
def test_sections_written_with_one_hash_get_the_same_styles(user):
    markdown = "# Jane Example\n\n# Experience\n\n## Analyst\n\nSample Ltd | 2020\n"
    assert [style for style, _ in paragraphs(export_markdown_to_docx(markdown, owner=user))] == [
        "Title",
        "Heading 1",
        "Heading 2",
        "Heading 3",
    ]


@needs_pandoc
def test_letter_keeps_prose_and_sign_off(user):
    assert paragraphs(export_markdown_to_docx(LETTER, owner=user)) == [
        ("Title", "Jane Example"),
        ("Contact Details", "jane@example.com"),
        ("Letter Opening", "17 December 2026"),
        ("Letter Text", "Dear hiring manager,"),
        ("Letter Text", "I am applying for the role. I have done this work before."),
        ("Letter List", "Available in March"),
        ("Letter Text", "Kind regards,\nJane Example"),
    ]


@needs_pandoc
def test_empty_document_exports(user):
    assert paragraphs(export_markdown_to_docx("", owner=user)) == []


@needs_pandoc
def test_default_look_is_a_compact_cv(user):
    docx = export_markdown_to_docx(CV, owner=user)
    section = style_properties(docx, "heading 1")
    assert section["run.color.val"] == "17365D"
    assert "run.caps" in section
    assert "paragraph.pBdr" in section
    assert style_properties(docx, "body text")["run.sz.val"] == "19"
    with zipfile.ZipFile(io.BytesIO(docx)) as archive:
        document = archive.read("word/document.xml").decode()
        numbering = archive.read("word/numbering.xml").decode()
    assert 'w:left="936"' in document
    assert 'w:hanging="198"' in numbering
    assert 'w:left="720"' not in numbering


def test_template_with_own_style_names_is_recognised():
    template = read_template(io.BytesIO(word_template()))
    assert names_of(template, guess_roles(template)) == {
        "title": "CV Name",
        "headline": "CV Headline",
        "contact": "Normal",
        "section": "Section Header",
        "role": "Role Title",
        "company": "Company Line",
        "body": "Normal",
        "list": "CV Bullet",
    }


@needs_pandoc
def test_export_takes_over_the_look_of_the_template(user):
    save_template(user)
    docx = export_markdown_to_docx(CV, owner=user)

    title = style_properties(docx, "title")
    assert (title["run.sz.val"], title["run.color.val"]) == ("44", "17365D")
    assert title["paragraph.jc.val"] == "center"
    assert title["run.rFonts.ascii"] == "Aptos"
    # The file's own "heading 1" has a translated id, and its look is not used in the CV.
    section = style_properties(docx, "heading 1")
    assert (section["run.sz.val"], section["run.color.val"]) == ("20", "17365D")
    assert section["paragraph.spacing.before"] == "140"
    assert "run.caps" in section
    assert style_properties(docx, "heading 2")["run.color.val"] == "1F1F1F"
    assert style_properties(docx, "heading 3")["run.color.val"] == "3F5368"
    contact = style_properties(docx, "contact details")
    assert (contact["run.sz.val"], contact["run.color.val"]) == ("17", "505050")
    assert style_properties(docx, "body text")["run.sz.val"] == "18"
    assert style_properties(docx, "lead in")["run.color.val"] == "17365D"

    styles = [style for style, _ in paragraphs(docx)]
    assert styles[:5] == ["Title", "Subtitle", "Contact Details", "Header Rule", "heading 1"]
    with zipfile.ZipFile(io.BytesIO(docx)) as archive:
        document = archive.read("word/document.xml").decode()
        numbering = archive.read("word/numbering.xml").decode()
        content = "".join(
            archive.read(name).decode() for name in archive.namelist() if name.endswith(".xml")
        )
    assert 'w:w="12240"' in document
    assert 'w:left="893"' in document
    assert 'w:num="2"' not in document
    assert 'w:left="259"' in numbering
    assert "Sample footer" in content
    assert "SAM SAMPLE" not in content


def test_prepared_reference_has_no_dangling_extensions(tmp_path):
    """Word refuses files whose mc:Ignorable names a prefix that is not declared."""
    path = tmp_path / "cv.docx"
    path.write_bytes(word_template())
    with (
        open_prepared_reference(path) as prepared,
        zipfile.ZipFile(prepared.path) as archive,
    ):
        for part in ("word/styles.xml", "word/document.xml"):
            assert b"Ignorable" not in archive.read(part)


def test_template_without_text_keeps_its_styles(tmp_path):
    path = tmp_path / "styles.docx"
    path.write_bytes(word_template(paragraphs=""))
    with open_prepared_reference(path) as prepared:
        section = style_properties(prepared.path.read_bytes(), "heading 1")
    assert section["run.color.val"] == "365F91"


def test_white_sidebar_text_stays_readable(tmp_path):
    white = '<w:color w:val="FFFFFF"/><w:sz w:val="44"/>'
    text = "<w:t>Sam Sample</w:t>"
    body = "<w:p><w:r><w:t>Plain text that is long enough to be the body.</w:t></w:r></w:p>"
    path = tmp_path / "dark.docx"
    path.write_bytes(
        word_template(paragraphs=f"<w:p><w:r><w:rPr>{white}</w:rPr>{text}</w:r></w:p>{body}")
    )
    with open_prepared_reference(path) as prepared:
        title = style_properties(prepared.path.read_bytes(), "title")
    assert title["run.sz.val"] == "44"
    assert "run.color.val" not in title


@pytest.mark.parametrize("content", [b"PK\x03\x04" + b"\x00" * 32, b"not a zip"])
def test_unreadable_template_is_an_error(content):
    with pytest.raises(TemplateError):
        read_template(io.BytesIO(content))


def test_upload_rejects_a_file_that_is_not_a_word_document(auth_client, user):
    upload = SimpleUploadedFile("cv.docx", b"PK\x03\x04" + b"\x00" * 32)
    response = auth_client.post(reverse("authored-style"), {"file": upload})
    assert response.status_code == 200
    assert "could not be read as a Word document" in response.content.decode()
    assert not ExportStyleTemplate.objects.filter(owner=user).exists()


def test_upload_shows_the_mapping_for_review(auth_client):
    upload = SimpleUploadedFile("cv.docx", word_template())
    response = auth_client.post(reverse("authored-style"), {"file": upload}, follow=True)
    form = response.context["map_form"]
    assert form["section"].initial.startswith("Section Header|")
    assert "Section Header: Aptos 10 pt, bold, capitals, #17365D" in response.content.decode()


def test_mapping_can_be_adjusted_and_reset(auth_client, user):
    template = save_template(user)
    page = auth_client.get(reverse("authored-style"))
    choices = {name: field.initial for name, field in page.context["map_form"].fields.items()}
    choices |= {"section": choices["role"], "headline": ""}
    response = auth_client.post(reverse("authored-style-map"), choices)
    assert response.status_code == 302
    template.refresh_from_db()
    with open_prepared_reference(Path(template.file.path), template.style_map) as prepared:
        section = style_properties(prepared.path.read_bytes(), "heading 1")
    assert section["run.color.val"] == "1F1F1F"
    page = auth_client.get(reverse("authored-style"))
    assert page.context["map_form"]["headline"].initial == ""

    auth_client.post(reverse("authored-style-map"), {"reset": "1"})
    template.refresh_from_db()
    assert template.style_map == {}


def test_mapping_rejects_a_look_the_file_does_not_have(auth_client, user):
    template = save_template(user)
    response = auth_client.post(reverse("authored-style-map"), {"body": "Other|Comic Sans"})
    assert response.status_code == 200
    assert response.context["map_form"].errors["body"]
    template.refresh_from_db()
    assert template.style_map == {}


def test_replacing_the_file_drops_the_old_choices(auth_client, user):
    save_template(user, style_map={"headline": ""})
    auth_client.post(
        reverse("authored-style"), {"file": SimpleUploadedFile("new.docx", word_template())}
    )
    template = ExportStyleTemplate.objects.get(owner=user)
    assert template.style_map == {}
    assert template.original_filename == "new.docx"


def test_mapping_without_a_template_is_404(auth_client):
    assert auth_client.post(reverse("authored-style-map"), {}).status_code == 404


def test_unusable_stored_template_is_explained(auth_client, user, monkeypatch):
    """A file stored before uploads were checked must not fail silently."""
    monkeypatch.setattr("tracker.authored_export.shutil.which", lambda name: name)
    monkeypatch.setattr("tracker.authored_export._run_pandoc", lambda *a, **k: b'{"blocks": []}')
    save_template(user, content=b"PK\x03\x04broken")
    document = AuthoredDocument.objects.create(owner=user, kind="cv", name="CV", body=CV)
    response = auth_client.get(reverse("authored-export", args=[document.pk, "docx"]), follow=True)
    assert "style template cannot be used" in response.content.decode()
    assert "could not be read" in auth_client.get(reverse("authored-style")).content.decode()


def test_preview_renders_the_sample_cv(auth_client, monkeypatch):
    seen = []

    def fake_export(markdown, *, owner):
        seen.append(markdown)
        return b"docx", b"%PDF-1.4"

    monkeypatch.setattr("tracker.authored_views.export_markdown", fake_export)
    response = auth_client.get(reverse("authored-style-preview"))
    assert response["Content-Type"] == "application/pdf"
    assert seen[0].startswith("# Jane Example")
