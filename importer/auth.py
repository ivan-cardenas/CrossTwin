"""Staff-only access for the importer views.

The importer writes into every domain model and starts external downloads, so
only logged-in staff may use it (same rule as map editing, core/editing.py).
HTML pages send anonymous users to the login page; JSON/fetch endpoints answer
401 (not logged in) or 403 (logged in, not staff) with an `error` body.
"""
from functools import wraps

from django.contrib.auth.views import redirect_to_login

from core.http import problem


def staff_required(view=None, *, json=False):
    """Decorator: allow only authenticated staff. `json=True` for fetch endpoints."""

    def decorator(func):
        @wraps(func)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if user.is_authenticated and user.is_staff:
                return func(request, *args, **kwargs)
            if json:
                if not user.is_authenticated:
                    return problem(401, 'Log in as a staff user.')
                return problem(403, 'The importer requires a staff login.')
            return redirect_to_login(request.get_full_path())

        return wrapper

    return decorator(view) if view is not None else decorator
