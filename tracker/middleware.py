"""Security headers for authenticated pages."""


class ContentSecurityPolicyMiddleware:
    """A conservative CSP: scripts and styles load only from this site."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request, response):
        response = self.get_response(request)
        if getattr(request, "user", None) and request.user.is_authenticated:
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; "
                "script-src 'self'; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; "
                "font-src 'self'; "
                "connect-src 'self'; "
                "frame-ancestors 'none'; "
                "base-uri 'self'; "
                "form-action 'self'",
            )
        return response
