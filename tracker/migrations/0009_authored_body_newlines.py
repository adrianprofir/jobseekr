from django.db import migrations
from django.db.models import F, Value
from django.db.models.functions import Replace


def normalize_newlines(apps, schema_editor):
    """Bodies saved through the plain form kept the browser's CRLF line endings."""
    AuthoredDocument = apps.get_model("tracker", "AuthoredDocument")
    AuthoredDocument.objects.update(
        body=Replace(
            Replace(F("body"), Value("\r\n"), Value("\n")),
            Value("\r"),
            Value("\n"),
        )
    )


class Migration(migrations.Migration):
    dependencies = [
        ("tracker", "0008_authored_sent_format"),
    ]

    operations = [
        migrations.RunPython(normalize_newlines, migrations.RunPython.noop),
    ]
