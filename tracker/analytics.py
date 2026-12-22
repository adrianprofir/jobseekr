"""Optional PostHog analytics (enabled only when POSTHOG_PROJECT_KEY is set)."""

from urllib.parse import urlsplit

from django.conf import settings


def analytics_enabled_for_request(request) -> bool:
    """True when the public analytics bundle should be rendered for this request."""
    if not settings.POSTHOG_PROJECT_KEY:
        return False
    return not request.path.startswith("/admin")


def analytics_csp_sources(request) -> tuple[list[str], list[str]]:
    """The script-src and connect-src origins PostHog needs on top of 'self'."""
    if not analytics_enabled_for_request(request):
        return [], []
    api_host = settings.POSTHOG_HOST
    # The rewrite static/js/analytics.js makes to find array.js on the asset host.
    assets = _origin(api_host.replace(".i.", "-assets.i.", 1))
    # The SDK sends events to the API host and fetches its config from the asset host.
    connect = dict.fromkeys([_origin(api_host), assets])
    return [assets] if assets else [], [origin for origin in connect if origin]


def _origin(url: str) -> str:
    """scheme://host[:port] of an absolute URL, empty for a same-origin path."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""


def analytics_context(request) -> dict:
    """Template context for the shared consent banner and PostHog loader."""
    if not analytics_enabled_for_request(request):
        return {}
    return {
        "analytics": {
            "project_key": settings.POSTHOG_PROJECT_KEY,
            "api_host": settings.POSTHOG_HOST,
            "ui_host": settings.POSTHOG_UI_HOST,
            "app_name": settings.ANALYTICS_APP_NAME,
            "cookie_domain": settings.ANALYTICS_COOKIE_DOMAIN,
            "secure_cookies": request.is_secure(),
        }
    }
