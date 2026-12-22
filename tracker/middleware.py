"""Security headers for authenticated pages."""

from .analytics import analytics_csp_sources


class ContentSecurityPolicyMiddleware:
    """A conservative CSP: scripts and styles load only from this site.

    With PostHog configured, its hosts are allowed too (see analytics_csp_sources).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if getattr(request, "user", None) and request.user.is_authenticated:
            scripts, connections = analytics_csp_sources(request)
            script_src = " ".join(["'self'", *scripts])
            connect_src = " ".join(["'self'", *connections])
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; "
                f"script-src {script_src}; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; "
                "font-src 'self'; "
                f"connect-src {connect_src}; "
                "frame-ancestors 'none'; "
                "base-uri 'self'; "
                "form-action 'self'",
            )
        return response
