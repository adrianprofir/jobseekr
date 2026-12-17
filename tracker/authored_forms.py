from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from .authored_reference import effective_roles
from .authored_styles import TemplateError, TemplateLooks, read_template
from .forms import limit_demo_text, validate_document_file
from .models import AuthoredDocument


class AuthoredDocumentForm(forms.ModelForm):
    class Meta:
        model = AuthoredDocument
        fields = ["kind", "name", "body"]
        widgets = {
            "name": forms.TextInput(attrs={"autofocus": True}),
            "body": forms.Textarea(attrs={"rows": 16}),
        }

    def __init__(self, *args, owner, is_base=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.owner = owner
        self.is_base = is_base
        if self.instance.pk:
            self.fields["kind"].widget = forms.HiddenInput()
        limit_demo_text(self)
        if "body" in self.fields and settings.DEMO_MODE:
            limit = settings.SANDBOX_MAX_AUTHORED_BODY_CHARS
            self.fields["body"].max_length = limit
            self.fields["body"].widget.attrs["maxlength"] = str(limit)

    def clean(self):
        cleaned = super().clean()
        if self.is_base and settings.DEMO_MODE:
            count = AuthoredDocument.objects.filter(
                owner=self.owner, application__isnull=True
            ).count()
            if not self.instance.pk and count >= settings.SANDBOX_MAX_AUTHORED_BASE_DOCUMENTS:
                raise ValidationError(
                    f"A demo account holds at most {settings.SANDBOX_MAX_AUTHORED_BASE_DOCUMENTS} "
                    "base written documents."
                )
        return cleaned

    def save(self, commit=True):
        doc = super().save(commit=False)
        doc.owner = self.owner
        if commit:
            doc.save()
        return doc


class CopyFromBaseForm(forms.Form):
    base = forms.ModelChoiceField(queryset=AuthoredDocument.objects.none(), label="Base document")

    def __init__(self, *args, owner, application, **kwargs):
        super().__init__(*args, **kwargs)
        self.application = application
        self.fields["base"].queryset = AuthoredDocument.objects.filter(
            owner=owner, application__isnull=True
        )


class MarkSentForm(forms.Form):
    fmt = forms.ChoiceField(
        label="File sent",
        choices=AuthoredDocument.SentFormat.choices,
        widget=forms.RadioSelect,
        initial=AuthoredDocument.SentFormat.PDF,
    )
    replace_attachment = forms.BooleanField(
        label="Replace the CV or cover letter already recorded for this application",
        required=False,
    )


class ExportStyleTemplateForm(forms.Form):
    file = forms.FileField(
        label="Word file (.docx)",
        validators=[validate_document_file],
        widget=forms.FileInput(attrs={"accept": ".docx"}),
    )

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if not upload.name.lower().endswith(".docx"):
            raise ValidationError("Upload a Word (.docx) file.")
        try:
            read_template(upload)
        except TemplateError as exc:
            raise ValidationError(str(exc)) from exc
        upload.seek(0)
        return upload


class StyleMapForm(forms.Form):
    """Which look of the uploaded Word file each part of a document gets."""

    PARTS = {
        "title": ("Name", "# Name"),
        "headline": ("Headline", "The first line under the name"),
        "contact": ("Contact details", "The next lines under the name"),
        "section": ("Section heading", "## Section"),
        "role": ("Role title", "### Role"),
        "company": ("Company and dates", "The line under a role, a bold line, or ####"),
        "body": ("Body text", "Plain text"),
        "list": ("List items", "- item"),
    }

    def __init__(self, *args, template: TemplateLooks, style_map: dict[str, str], **kwargs):
        super().__init__(*args, **kwargs)
        roles = effective_roles(template, style_map)
        looks = [(look.key, look.label) for look in template.looks]
        for role, (label, markdown) in self.PARTS.items():
            # Everything else can be derived from the body text.
            derived = [] if role == "body" else [("", "Not in this file - derive it from the text")]
            self.fields[role] = forms.ChoiceField(
                label=label,
                help_text=markdown,
                choices=[*derived, *looks],
                initial=roles[role],
                required=role == "body",
            )
