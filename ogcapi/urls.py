"""Lazy mount of pygeoapi's Django URLconf under ``/ogc/``.

``pygeoapi.django_.urls`` imports numpy/shapely/pyproj, so it must not load
with the URLconf. ``include()`` would import it immediately (and ``reverse()``
walks every nested resolver), so instead one catch-all route resolves the rest
of the path against pygeoapi's URLconf on the first ``/ogc/`` request.

pygeoapi 0.24 wraps its routes as ``path('^v1/', include(...))``; Django's
``path()`` treats ``^`` literally, so that prefix route never matches. We strip
the version prefix ourselves and resolve against the inner patterns.
"""
from functools import lru_cache

from django.conf import settings
from django.http import Http404
from django.urls import Resolver404, URLResolver, re_path
from django.urls.resolvers import RegexPattern
from django.views.decorators.csrf import csrf_exempt

from ogcapi import auth


# Conformance classes pygeoapi declares unconditionally but CrossTwin does not
# offer: Features Part 4 (transactions). Writes would bypass save() and the DAG
# receivers (docs/claude/dag-contract.md), so no collection is ``editable`` and
# the class must not be advertised.
NOT_OFFERED = ('ogcapi-features-4/', 'ogcapi-records-4/')


def _drop_unoffered_conformance():
    from pygeoapi.api import itemtypes
    for name in ('CONFORMANCE_CLASSES_FEATURES', 'CONFORMANCE_CLASSES_RECORDS'):
        classes = getattr(itemtypes, name)
        classes[:] = [c for c in classes if not any(p in c for p in NOT_OFFERED)]


def tile_matrix_set(request, tilematrixset_id):
    """GET /TileMatrixSets/{id}. pygeoapi 0.24's Django view of this route calls the list handler
    (tilematrixsets) with the id (TypeError, 500); this one calls the single-set handler."""
    from pygeoapi.api import tiles as tiles_api
    from pygeoapi.django_.views import execute_from_django
    return execute_from_django(tiles_api.tilematrixset, request, tilematrixset_id)


@lru_cache(maxsize=1)
def _inner_resolver():
    from pygeoapi.django_ import urls as pygeoapi_urls  # heavy import, once
    _drop_unoffered_conformance()
    patterns = pygeoapi_urls.urlpatterns
    if settings.API_RULES.get_url_prefix():
        patterns = patterns[0].url_patterns  # the routes inside path('^v1/', ...)
    fixed = [re_path(r'^TileMatrixSets/(?P<tilematrixset_id>[^/]+)$', tile_matrix_set)]
    return URLResolver(RegexPattern(r'^/'), fixed + list(patterns))


# csrf_exempt: the read-only what-if processes are open POSTs for API clients.
# ogcapi.auth.check enforces login, is_staff and CSRF on the write processes and
# on deleting jobs.
@csrf_exempt
def ogc_dispatch(request, rest=''):
    resolver = _inner_resolver()
    # LazyDict fills on first access; json's C encoder reads the raw dict, so load now.
    len(settings.PYGEOAPI_CONFIG), len(settings.OPENAPI_DOCUMENT)
    prefix = settings.API_RULES.get_url_prefix()  # e.g. 'v1' (no slashes)
    if prefix:
        if rest != prefix and not rest.startswith(prefix + '/'):
            raise Http404('Unknown OGC API path')
        rest = rest[len(prefix):]
    path = '/' + rest.lstrip('/')
    denied = auth.check(request, path)
    if denied is not None:
        return denied
    try:
        match = resolver.resolve(path)
    except Resolver404:
        raise Http404('Unknown OGC API path')
    auth.set_current_user(getattr(request, 'user', None))
    try:
        response = match.func(request, *match.args, **match.kwargs)
    finally:
        auth.set_current_user(None)
    if response.headers.get('Location', '').endswith('/jobs/None'):
        del response['Location']      # a read-only what-if ran without a job (ogcapi/manager.py)
    return response


urlpatterns = [
    re_path(r'^(?P<rest>.*)$', ogc_dispatch, name='ogc'),
]
