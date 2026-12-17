"""Remember export bytes per document revision so mark-as-sent can freeze a prior download."""

from django.core.cache import cache

_CACHE_PREFIX = "authored-export"
_TTL_SECONDS = 60 * 60 * 24


def _key(document, fmt: str) -> str:
    revision = document.updated_at.isoformat() if document.updated_at else "0"
    return f"{_CACHE_PREFIX}:{document.pk}:{fmt}:{revision}"


def remember_export(document, fmt: str, content: bytes) -> None:
    cache.set(_key(document, fmt), content, timeout=_TTL_SECONDS)


def recall_export(document, fmt: str) -> bytes | None:
    value = cache.get(_key(document, fmt))
    return value if isinstance(value, bytes) else None
