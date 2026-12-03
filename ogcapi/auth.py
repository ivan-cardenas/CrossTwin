"""Who may run what at /ogc/v1.

Reading is open (every GET). Writing is staff only: executing a process of
``ogcapi.processes.WRITE_PROCESS_IDS`` and deleting a job need a logged-in staff
user (the Django session, as on the map) and, being session-authenticated
writes, a valid CSRF token. Failures are OGC API exceptions (401 not logged in,
403 not allowed). The dispatcher is csrf_exempt for the open what-if POSTs, so
this module enforces CSRF itself where it matters.
"""
import re
import threading

from django.http import JsonResponse
from django.middleware.csrf import CsrfViewMiddleware

from ogcapi.processes import WRITE_PROCESS_IDS

EXECUTE = re.compile(r'^/processes/(?P<pid>[^/]+)/execution/?$')
JOB = re.compile(r'^/jobs/(?P<jid>[^/]+)/?$')

_current = threading.local()


def exception(status, code, description):
    """An OGC API exception body (application/json)."""
    return JsonResponse({'code': code, 'description': description}, status=status)


def requires_staff(method, path):
    """True for the requests only staff may make; ``path`` is relative to the API root (/processes/...)."""
    if method == 'POST':
        match = EXECUTE.match(path)
        return bool(match and match.group('pid') in WRITE_PROCESS_IDS)
    if method == 'DELETE':
        return bool(JOB.match(path))
    return False


def check(request, path):
    """None when the request may go on, else the error response."""
    if not requires_staff(request.method, path):
        return None
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return exception(401, 'Unauthorized', 'Log in as a staff user (session login) to run this process.')
    if not user.is_staff:
        return exception(403, 'Forbidden', 'This operation needs a staff account.')
    failure = CsrfViewMiddleware(lambda r: None).process_view(request, None, (), {})
    if failure is not None:
        return exception(403, 'Forbidden', 'CSRF verification failed: send the X-CSRFToken header.')
    return None


def set_current_user(user):
    """The submitting user for the job manager, which runs in the same request thread."""
    _current.user_id = user.pk if user is not None and user.is_authenticated else None


def current_user_id():
    return getattr(_current, 'user_id', None)
