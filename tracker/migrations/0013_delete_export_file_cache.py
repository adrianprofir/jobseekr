"""Delete the files of the former export cache, which outlived their documents."""

import logging
import os
from pathlib import Path

from django.conf import settings
from django.db import migrations

logger = logging.getLogger("tracker.migrations")


def delete_export_files(apps, schema_editor):
    folder = Path(
        os.environ.get("AUTHORED_EXPORT_CACHE_DIR")
        or Path(settings.PRIVATE_MEDIA_ROOT) / ".export-cache"
    )
    # Django's file cache: its entries, and temporary files left by an interrupted write.
    files = [*folder.glob("*.djcache"), *folder.glob("tmp????????")]
    for path in files:
        path.unlink(missing_ok=True)
    if files:
        logger.info("Deleted %d file(s) of the old export cache", len(files))
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()


class Migration(migrations.Migration):
    dependencies = [("tracker", "0012_cachedexport")]

    operations = [migrations.RunPython(delete_export_files, migrations.RunPython.noop)]
