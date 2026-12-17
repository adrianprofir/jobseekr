"""A fictional Word CV with its own style names, as Word users typically have them.

None of its paragraphs use the styles pandoc writes to, and parts are formatted by hand:
the contact line, the bold labels and the line under the name.
"""

import io
import zipfile

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
EXTENSIONS = (
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" mc:Ignorable="w14"'
)
FONTS = '<w:rFonts w:ascii="Aptos" w:eastAsia="Aptos" w:hAnsi="Aptos"/>'
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
OFFICE = "application/vnd.openxmlformats-officedocument.wordprocessingml"
RELATIONS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"


def _style(name, paragraph, run, *, attributes='w:customStyle="1"', style_id=None):
    style_id = style_id or name.replace(" ", "")
    return (
        f'<w:style w:type="paragraph" {attributes} w:styleId="{style_id}"><w:name w:val="{name}"/>'
        f"<w:pPr>{paragraph}</w:pPr><w:rPr>{FONTS}{run}</w:rPr></w:style>"
    )


STYLES = (
    f"{HEAD}<w:styles {W} {EXTENSIONS}><w:docDefaults><w:rPrDefault><w:rPr>"
    '<w:rFonts w:asciiTheme="minorHAnsi" w:hAnsiTheme="minorHAnsi"/><w:sz w:val="22"/>'
    '</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="200" w:line="276" '
    'w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
    + _style(
        "Normal",
        '<w:spacing w:after="50" w:line="245" w:lineRule="auto"/>',
        '<w:sz w:val="18"/>',
        attributes='w:default="1"',
    )
    # Word adds this style to every document; the CV does not use it.
    + _style(
        "heading 1",
        '<w:spacing w:before="480"/>',
        '<w:color w:val="365F91"/><w:sz w:val="28"/>',
        attributes="",
        style_id="Overskrift1",
    )
    + _style(
        "CV Name",
        '<w:spacing w:after="20"/>',
        '<w:b/><w:color w:val="17365D"/><w:sz w:val="44"/>',
    )
    + _style(
        "CV Headline",
        '<w:spacing w:after="80"/>',
        '<w:b/><w:color w:val="3F5368"/><w:sz w:val="21"/>',
    )
    + _style(
        "Section Header",
        '<w:keepNext/><w:spacing w:before="140" w:after="60"/>',
        '<w:b/><w:caps/><w:color w:val="17365D"/><w:sz w:val="20"/>',
    )
    + _style(
        "Role Title",
        '<w:spacing w:before="80" w:after="0"/>',
        '<w:b/><w:color w:val="1F1F1F"/><w:sz w:val="20"/>',
    )
    + _style(
        "Company Line",
        '<w:spacing w:after="40"/>',
        '<w:b/><w:color w:val="3F5368"/><w:sz w:val="18"/>',
    )
    + _style(
        "CV Bullet",
        '<w:spacing w:after="42"/><w:ind w:left="259" w:hanging="187"/>',
        '<w:sz w:val="18"/>',
    )
    + "</w:styles>"
)


def _run(text, properties=""):
    return f'<w:r><w:rPr>{properties}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def _paragraph(content, style="", direct=""):
    style = f'<w:pStyle w:val="{style}"/>' if style else ""
    content = content if content.startswith("<") or not content else _run(content)
    return f"<w:p><w:pPr>{style}{direct}</w:pPr>{content}</w:p>"


def _role(title, company, *bullets):
    return (
        _paragraph(title, "RoleTitle")
        + _paragraph(company, "CompanyLine")
        + "".join(_paragraph(f"• {text}", "CVBullet") for text in bullets)
    )


def _label(label, text):
    bold = '<w:b/><w:color w:val="17365D"/>'
    return _paragraph(_run(label, bold) + _run(text), direct='<w:spacing w:after="44"/>')


GREY = '<w:color w:val="505050"/><w:sz w:val="17"/>'
PARAGRAPHS = (
    _paragraph("SAM SAMPLE", "CVName", '<w:jc w:val="center"/>')
    + _paragraph("WAREHOUSE LEAD | SAFETY", "CVHeadline", '<w:jc w:val="right"/>')
    + _paragraph(
        _run("Sampletown | +45 00 00 00 00 | sam@example.com | ", GREY)
        + _run("example.com/sam", '<w:color w:val="1F4E79"/>'),
        direct='<w:spacing w:after="100"/><w:jc w:val="right"/>',
    )
    + _paragraph(
        "",
        direct='<w:pBdr><w:bottom w:val="single" w:sz="10" w:space="1" w:color="17365D"/></w:pBdr>',
    )
    + _paragraph("Profile", "SectionHeader")
    + _paragraph("Warehouse lead who keeps goods moving and people safe. " * 4)
    + _paragraph("Experience", "SectionHeader")
    + _role("Warehouse Lead", "Sample Storage | 2020 - 2024", "Ran two shifts.", "Cut errors.")
    + _role("Forklift Driver", "Example Goods | 2016 - 2020", "Moved goods.", "Trained staff.")
    + _paragraph("Skills", "SectionHeader")
    + _label("Safety:", " Risk assessment, training and audits in daily operations.")
    + _label("Systems:", " Stock control, scanners and spreadsheets.")
)

PARTS = {
    "[Content_Types].xml": (
        f'{HEAD}<Types xmlns="{PACKAGE}/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/word/document.xml" ContentType="{OFFICE}.document.main+xml"/>'
        f'<Override PartName="/word/styles.xml" ContentType="{OFFICE}.styles+xml"/>'
        f'<Override PartName="/word/footer1.xml" ContentType="{OFFICE}.footer+xml"/></Types>'
    ),
    "_rels/.rels": (
        f'{HEAD}<Relationships xmlns="{PACKAGE}/relationships"><Relationship Id="rId1" '
        f'Type="{RELATIONS}/officeDocument" Target="word/document.xml"/></Relationships>'
    ),
    "word/_rels/document.xml.rels": (
        f'{HEAD}<Relationships xmlns="{PACKAGE}/relationships">'
        f'<Relationship Id="rId1" Type="{RELATIONS}/styles" Target="styles.xml"/>'
        f'<Relationship Id="rId2" Type="{RELATIONS}/footer" Target="footer1.xml"/></Relationships>'
    ),
    "word/footer1.xml": f"{HEAD}<w:ftr {W}>{_paragraph('Sample footer')}</w:ftr>",
    "word/styles.xml": STYLES,
}


def word_template(paragraphs=PARAGRAPHS):
    """The template as DOCX bytes."""
    document = (
        f"{HEAD}<w:document {W} {R} {EXTENSIONS}><w:body>{paragraphs}<w:sectPr>"
        '<w:footerReference w:type="default" r:id="rId2"/>'
        '<w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="648" w:right="893" w:bottom="648" w:left="893" w:header="720" '
        'w:footer="720" w:gutter="0"/><w:cols w:num="2" w:space="720"/>'
        "</w:sectPr></w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in {**PARTS, "word/document.xml": document}.items():
            archive.writestr(name, content)
    return buffer.getvalue()
