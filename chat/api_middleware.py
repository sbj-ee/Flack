"""Let requests that carry an Authorization: Bearer header skip Django's CSRF
check on /api/v1/ paths.

A Bearer token is never attached automatically by a browser, so such a request
cannot be forged cross-site. Session-cookie requests keep full CSRF protection.
Authentication itself (including rejecting invalid tokens) happens in the view.
"""


class BearerCSRFExemptMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith('/api/v1/'):
            parts = request.META.get('HTTP_AUTHORIZATION', '').split(None, 1)
            if parts and parts[0].lower() == 'bearer':
                request._dont_enforce_csrf_checks = True
        return self.get_response(request)
