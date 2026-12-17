from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tracker", "0007_authored_documents"),
    ]

    operations = [
        migrations.AddField(
            model_name="authoreddocument",
            name="sent_format",
            field=models.CharField(
                blank=True,
                choices=[("docx", "Word"), ("pdf", "PDF")],
                max_length=4,
            ),
        ),
    ]