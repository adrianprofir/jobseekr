from django.db import migrations, models

from tracker.posting_body import legacy_plain_to_markdown


def copy_plain_to_markdown(apps, schema_editor):
    Application = apps.get_model("tracker", "Application")
    for row in Application.objects.exclude(posting_text="").filter(posting_markdown=""):
        row.posting_markdown = legacy_plain_to_markdown(row.posting_text)
        row.save(update_fields=["posting_markdown"])


class Migration(migrations.Migration):
    dependencies = [
        ("tracker", "0005_owner_required"),
    ]

    operations = [
        migrations.AddField(
            model_name="application",
            name="posting_markdown",
            field=models.TextField(
                blank=True,
                help_text=(
                    "Markdown copy of the ad, kept so you can read it after the posting is taken down."
                ),
                verbose_name="copy of the job ad",
            ),
        ),
        migrations.AlterField(
            model_name="application",
            name="posting_text",
            field=models.TextField(
                blank=True,
                help_text="Plain-text search index for the saved ad copy.",
            ),
        ),
        migrations.RunPython(copy_plain_to_markdown, migrations.RunPython.noop),
    ]