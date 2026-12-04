"""One error shape for the JSON endpoints of the map and the domain apps.

NL API Strategie API-46/47 asks for RFC 9457 problem details
(``application/problem+json``: ``type``, ``title``, ``status``, ``detail``).
``problem()`` returns that; ``error`` repeats ``detail`` because the map's own
JS (``core/static/js/Http.js``) and older callers read ``{"error": ...}``.

/ogc/v1 keeps OGC API exceptions (``{"code", "description"}``, ogcapi/auth.py):
see docs/claude/ogc-api.md.
"""
from http import HTTPStatus

from django.http import JsonResponse

PROBLEM_JSON = 'application/problem+json'


def problem(status, detail, title=None, **extra):
    """A problem-details response. ``extra`` members are added as they are (e.g. ``using_mock``)."""
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        phrase = 'Error'
    detail = str(detail)
    body = {'type': 'about:blank', 'title': title or phrase, 'status': int(status),
            'detail': detail, 'error': detail, **extra}
    return JsonResponse(body, status=status, content_type=PROBLEM_JSON)
