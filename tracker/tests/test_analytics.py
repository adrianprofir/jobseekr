import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse


@pytest.fixture
def posthog_settings(settings):
    settings.POSTHOG_PROJECT_KEY = "phc_test"
    settings.POSTHOG_HOST = "https://eu.i.posthog.com"
    settings.ANALYTICS_COOKIE_DOMAIN = ""
    return settings


def test_no_analytics_markup_when_key_unset(client, db):
    page = client.get(reverse("login")).content.decode()
    assert "analytics-banner" not in page
    assert "analytics-config" not in page
    assert "analytics.js" not in page


def test_banner_and_loader_when_key_set(client, db, posthog_settings):
    page = client.get(reverse("login")).content.decode()
    assert 'id="analytics-banner"' in page
    assert 'id="analytics-config"' in page
    assert "analytics.js" in page
    assert "phc_test" in page
    assert "eu.i.posthog.com" in page
    assert "Analytics preferences" in page


def test_no_analytics_on_admin_login(client, db, posthog_settings):
    page = client.get("/admin/login/").content.decode()
    assert "analytics-banner" not in page
    assert "analytics-config" not in page
    assert "analytics.js" not in page


def test_no_analytics_on_admin_index(client, db, posthog_settings):
    user = get_user_model().objects.create_superuser("admin", "admin@example.com", "pw")
    client.force_login(user)
    page = client.get("/admin/").content.decode()
    assert "analytics-banner" not in page
    assert "analytics-config" not in page


STRICT_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


def csp_of(response):
    return dict(
        directive.split(" ", 1) for directive in response["Content-Security-Policy"].split("; ")
    )


def test_csp_stays_strict_without_analytics(auth_client):
    response = auth_client.get(reverse("application-list"))
    assert response["Content-Security-Policy"] == STRICT_CSP


@pytest.mark.parametrize(
    ("host", "script_src", "connect_src"),
    [
        (
            "https://eu.i.posthog.com",
            "'self' https://eu-assets.i.posthog.com",
            "'self' https://eu.i.posthog.com https://eu-assets.i.posthog.com",
        ),
        (
            "https://us.i.posthog.com",
            "'self' https://us-assets.i.posthog.com",
            "'self' https://us.i.posthog.com https://us-assets.i.posthog.com",
        ),
        # A reverse proxy serves both, and only its origin is allowed.
        (
            "https://ph.example:8443/ingest",
            "'self' https://ph.example:8443",
            "'self' https://ph.example:8443",
        ),
        # A proxy on the app's own origin needs nothing on top of 'self'.
        ("/ingest", "'self'", "'self'"),
    ],
)
def test_csp_allows_only_the_posthog_hosts(
    auth_client, posthog_settings, host, script_src, connect_src
):
    posthog_settings.POSTHOG_HOST = host
    csp = csp_of(auth_client.get(reverse("application-list")))
    assert csp == csp_of({"Content-Security-Policy": STRICT_CSP}) | {
        "script-src": script_src,
        "connect-src": connect_src,
    }


def test_csp_stays_strict_on_admin_with_analytics(client, db, posthog_settings):
    user = get_user_model().objects.create_superuser("admin", "admin@example.com", "pw")
    client.force_login(user)
    assert client.get("/admin/")["Content-Security-Policy"] == STRICT_CSP
