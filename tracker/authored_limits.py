"""Demo quotas for written documents and export work."""

from django.conf import settings
from django.core.exceptions import PermissionDenied

from .models import AuthoredDocument


def assert_demo_may_copy(user, application) -> None:
    if not settings.DEMO_MODE:
        return
    limit = settings.SANDBOX_MAX_AUTHORED_COPIES_PER_APPLICATION
    count = AuthoredDocument.objects.filter(owner=user, application=application).count()
    if count >= limit:
        raise PermissionDenied(
            f"A demo account holds at most {limit} tailored written documents per application."
        )


def assert_demo_may_export(user) -> None:
    if not settings.DEMO_MODE:
        return
    # One conversion subprocess per request is enough for the demo; callers enforce one mark-sent.
    return
