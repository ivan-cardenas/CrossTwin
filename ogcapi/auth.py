"""Who may run what at /ogc/v1.

Reading is open (every GET) except ``/jobs`` (inputs and submitting user, staff
only). Writing is staff only: executing a process of
``ogcapi.processes.WRITE_PROCESS_IDS`` and deleting a job need a staff user, either
logged in (the Django session, as on the map; session writes also need a valid CSRF
token) or a script sending ``Authorization: Bearer <token>`` (``ogcapi.models.ApiToken``,
``manage.py ogc_token``; no session, so no CSRF token). Failures are OGC API exceptions (401 not logged in,
403 not allowed). The dispatcher is csrf_exempt for the open what-if POSTs, so
this module enforces CSRF itself where it matters.
"""
import re
import threading
from datetime import timedelta

from django.http import JsonResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.utils import timezone

from ogcapi.processes import WRITE_PROCESS_IDS

BEARER = re.compile(r'^Bearer\s+(\S+)$', re.IGNORECASE)
TOUCH_EVERY = timedelta(minutes=1)   # last_used is written at most once a minute per token
EXECUTE = re.compile(r'^/processes/(?P<pid>[^/]+)/execution/?$')
JOB = re.compile(r'^/jobs/(?P<jid>[^/]+)/?$')
JOBS_READ = re.compile(r'^/jobs(/.*)?$')  # a job row holds its inputs and the submitting user

_current = threading.local()


def exception(status, code, description):
    """An OGC API exception body (application/json)."""
    return JsonResponse({'code': code, 'description': description}, status=status)


def authenticate(request):
    """Resolve ``Authorization: Bearer <token>`` to ``request.user``.

    None when the request carries no bearer token (the session decides) or the token is good;
    else the 401 response. Tokens are never read from the URL (API Strategie API-58).
    """
    match = BEARER.match(request.headers.get('Authorization', ''))
    if not match:
        return None
    from ogcapi.models import ApiToken
    token = ApiToken.objects.select_related('user').filter(token_hash=ApiToken.hash(match.group(1))).first()
    if token is None or not token.usable():
        response = exception(401, 'Unauthorized', 'The bearer token is invalid, expired or revoked.')
        response['WWW-Authenticate'] = 'Bearer error="invalid_token"'
        return response
    now = timezone.now()
    if token.last_used is None or now - token.last_used > TOUCH_EVERY:
        ApiToken.objects.filter(pk=token.pk).update(last_used=now)
    request.user = token.user
    request.ogc_token_auth = True   # not a cookie: nothing for CSRF to protect
    return None


def requires_staff(method, path):
    """True for the requests only staff may make; ``path`` is relative to the API root (/processes/...)."""
    if method == 'POST':
        match = EXECUTE.match(path)
        return bool(match and match.group('pid') in WRITE_PROCESS_IDS)
    if method == 'DELETE':
        return bool(JOB.match(path))
    if method in ('GET', 'HEAD'):
        return bool(JOBS_READ.match(path))
    return False


def check(request, path):
    """None when the request may go on, else the error response."""
    if not requires_staff(request.method, path):
        return None
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return exception(401, 'Unauthorized', 'Log in as a staff user (session) or send a bearer token (Authorization: Bearer <token>).')
    if not user.is_staff:
        return exception(403, 'Forbidden', 'This operation needs a staff account.')
    if getattr(request, 'ogc_token_auth', False):
        return None
    failure = CsrfViewMiddleware(lambda r: None).process_view(request, None, (), {})
    if failure is not None:
        return exception(403, 'Forbidden', 'CSRF verification failed: send the X-CSRFToken header.')
    return None


def set_current_user(user):
    """The submitting user for the job manager, which runs in the same request thread."""
    _current.user_id = user.pk if user is not None and user.is_authenticated else None


def current_user_id():
    return getattr(_current, 'user_id', None)
