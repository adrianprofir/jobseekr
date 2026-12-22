"""Remember export bytes per document revision so mark-as-sent can freeze a prior download.

The bytes live in the database, not in files: deleting a document or its account
deletes them in the same transaction. Entries older than TTL are purged by the next
download and by the demo's scheduler (`expire_sandboxes`).
"""

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import AuthoredDocument, CachedExport

logger = logging.getLogger(__name__)

TTL = timedelta(hours=24)
# The most downloads kept across all accounts; the oldest go first.
MAX_ENTRIES = 300


def remember_export(document, fmt: str, content: bytes) -> None:
    purge_expired_exports()
    with transaction.atomic():
        # A conversion takes seconds, and the document may have been deleted meanwhile.
        # The lock makes a deletion that starts now wait, so it takes this entry with it.
        documents = AuthoredDocument.objects.select_for_update().filter(pk=document.pk)
        if not documents.values("pk").first():
            return
        CachedExport.objects.update_or_create(
            document_id=document.pk,
            fmt=fmt,
            defaults={
                "revision": document.updated_at,
                "content": content,
                "created_at": timezone.now(),
            },
        )
        overflow = CachedExport.objects.order_by("-created_at", "-pk")[MAX_ENTRIES:]
        CachedExport.objects.filter(pk__in=overflow.values("pk")).delete()


def recall_export(document, fmt: str) -> bytes | None:
    content = (
        CachedExport.objects.filter(
            document_id=document.pk,
            fmt=fmt,
            revision=document.updated_at,
            created_at__gt=timezone.now() - TTL,
        )
        .values_list("content", flat=True)
        .first()
    )
    return None if content is None else bytes(content)


def purge_expired_exports() -> int:
    """Delete every cached download older than TTL; returns how many went."""
    gone, _ = CachedExport.objects.filter(created_at__lte=timezone.now() - TTL).delete()
    if gone:
        logger.info("Purged %d expired cached export(s)", gone)
    return gone
