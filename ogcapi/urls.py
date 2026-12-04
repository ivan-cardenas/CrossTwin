"""Lazy mount of pygeoapi's Django URLconf under ``/ogc/``.

``pygeoapi.django_.urls`` imports numpy/shapely/pyproj, so it must not load
with the URLconf. ``include()`` would import it immediately (and ``reverse()``
walks every nested resolver), so instead one catch-all route resolves the rest
of the path against pygeoapi's URLconf on the first ``/ogc/`` request.

pygeoapi 0.24 wraps its routes as ``path('^v1/', include(...))``; Django's
``path()`` treats ``^`` literally, so that prefix route never matches. We strip
the version prefix ourselves and resolve against the inner patterns.
"""
import hashlib
import re
from functools import lru_cache

from django.conf import settings
from django.http import HttpResponse
from django.urls import Resolver404, URLResolver, re_path
from django.urls.resolvers import RegexPattern
from django.utils.cache import get_conditional_response, patch_vary_headers
from django.views.decorators.csrf import csrf_exempt

from core import ratelimit
from ogcapi import auth, deprecations
from ogcapi.config import API_VERSION
from ogcapi.processes import WRITE_PROCESS_IDS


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


# CRSs a client may ask for with the Accept-Crs header (NL API Strategie API-40: EPSG:4326,
# 3857, 4258 and 28992) plus CRS84, the OGC default. A collection lists the ones it offers
# (ogc_config.EXTRA_CRS); pygeoapi answers 400 for one it does not.
_EPSG_URI = 'http://www.opengis.net/def/crs/EPSG/0/{}'
ACCEPT_CRS = {
    'CRS84': 'http://www.opengis.net/def/crs/OGC/1.3/CRS84',
    **{f'EPSG:{code}': _EPSG_URI.format(code) for code in (4326, 3857, 4258, 28992)},
}
_ITEMS = re.compile(r'^/collections/[^/]+/items(/[^/]+)?$')
CORS_METHODS = 'GET, HEAD, POST, DELETE, OPTIONS'
CORS_HEADERS = 'Content-Type, Accept, Accept-Crs, Content-Crs, Prefer, X-CSRFToken, Authorization'
CORS_EXPOSE = ('API-Version, Content-Crs, ETag, Location, Link, Warning, Sunset, '
               'X-Rate-Limit-Limit, X-Rate-Limit-Remaining, X-Rate-Limit-Reset, Retry-After')


def accept_crs_uri(header):
    """The OGC CRS URI for an ``Accept-Crs`` header value, or None when none of its CRSs is allowed.

    Accepts ``EPSG:4258`` and ``<http://www.opengis.net/def/crs/EPSG/0/4258>``, comma-separated
    in order of preference.
    """
    allowed = set(ACCEPT_CRS.values())
    for part in header.split(','):
        value = part.split(';')[0].strip().strip('<>')
        if value in allowed:
            return value
        if value.upper() in ACCEPT_CRS:
            return ACCEPT_CRS[value.upper()]
    return None


def _cors_origin(request):
    """Value for Access-Control-Allow-Origin, or None (CORS off, no Origin, origin not whitelisted)."""
    cfg = settings.OGC_API
    origin = request.headers.get('Origin')
    if not cfg.get('CORS') or not origin:
        return None
    allowed = cfg.get('CORS_ORIGINS') or ['*']
    if '*' in allowed:
        return '*'
    return origin if origin in allowed else None


def _rate_limit(request, path):
    """Count the request against its limit (core/ratelimit.py); the 429 response when exceeded.

    The open what-if executions run calculations, so they have their own, lower limit.
    """
    cfg = settings.OGC_API
    execute = auth.EXECUTE.match(path)
    open_what_if = request.method == 'POST' and execute and execute.group('pid') not in WRITE_PROCESS_IDS
    scope, spec = ('ogc-processes', cfg['RATE_PROCESSES']) if open_what_if else ('ogc', cfg['RATE_DEFAULT'])
    request.ogc_rate = ratelimit.hit(scope, request, spec)
    if request.ogc_rate is not None and not request.ogc_rate.allowed:
        return auth.exception(429, 'TooManyRequests',
                              f'Rate limit of {request.ogc_rate.limit} requests exceeded; '
                              f'retry in {request.ogc_rate.reset} seconds.')
    return None


def _announce(request, response, path):
    """Rate-limit headers and, for a deprecated path, Warning/Sunset/Link. Returns the headers set."""
    announced = {}
    rate = getattr(request, 'ogc_rate', None)
    if rate is not None:
        announced.update(rate.headers())
    endpoint = f"{settings.OGC_API_BASE_URL.rstrip('/')}/v{API_VERSION.split('.')[0]}"
    announced.update(deprecations.headers_for(path, endpoint))
    for name, value in announced.items():
        if name == 'Link' and 'Link' in response.headers:
            value = f"{response['Link']}, {value}"
        response[name] = value
    return announced


def _finish(request, response, path):
    """Headers every /ogc/ answer carries: API-Version, rate limit, deprecation, CORS, ETag (+304)."""
    response.headers.setdefault('API-Version', API_VERSION)
    announced = _announce(request, response, path)
    origin = _cors_origin(request)
    if origin:
        response['Access-Control-Allow-Origin'] = origin
        response['Access-Control-Expose-Headers'] = CORS_EXPOSE
        if origin != '*':
            patch_vary_headers(response, ('Origin',))
    if request.method not in ('GET', 'HEAD') or response.status_code != 200 or response.streaming:
        return response
    patch_vary_headers(response, ('Accept', 'Accept-Crs'))
    # /jobs rows are private to staff: never cached or tagged.
    if auth.JOBS_READ.match(path):
        response.headers.setdefault('Cache-Control', 'private, no-store')
        return response
    if 'ETag' not in response.headers:
        digest = hashlib.sha1(response.content, usedforsecurity=False).hexdigest()
        response['ETag'] = f'W/"{digest}"'
        response.headers.setdefault('Cache-Control', 'no-cache')   # reuse only after revalidating
    not_modified = get_conditional_response(request, etag=response['ETag'], response=response)
    if not_modified is None:
        return response
    for name in ('API-Version', 'Access-Control-Allow-Origin', 'Access-Control-Expose-Headers', *announced):
        if name in response.headers:
            not_modified[name] = response[name]
    return not_modified


def _map_accept_crs(request, path):
    """Translate ``Accept-Crs`` into ``crs=`` on the items endpoints; an error response when not allowed."""
    header = request.headers.get('Accept-Crs')
    if not header or request.method != 'GET' or 'crs' in request.GET or not _ITEMS.match(path):
        return None
    uri = accept_crs_uri(header)
    if uri is None:
        return auth.exception(406, 'NotAcceptable', 'Accept-Crs: none of the requested CRSs is available; '
                              'use one of ' + ', '.join(sorted(ACCEPT_CRS)) + '.')
    request.GET = request.GET.copy()
    request.GET['crs'] = uri
    return None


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
            return _finish(request, auth.exception(404, 'NotFound', 'Unknown OGC API path'), '')
        rest = rest[len(prefix):]
    path = '/' + rest.lstrip('/')
    if request.method == 'OPTIONS' and 'Access-Control-Request-Method' in request.headers:
        response = HttpResponse(status=204)   # CORS preflight
        if _cors_origin(request):
            response['Access-Control-Allow-Methods'] = CORS_METHODS
            response['Access-Control-Allow-Headers'] = CORS_HEADERS
            response['Access-Control-Max-Age'] = '86400'
        return _finish(request, response, path)
    failed = auth.authenticate(request)   # a bearer token replaces the session user
    if failed is not None:
        return _finish(request, failed, path)
    limited = _rate_limit(request, path)
    if limited is not None:
        return _finish(request, limited, path)
    denied = auth.check(request, path) or _map_accept_crs(request, path)
    if denied is not None:
        return _finish(request, denied, path)
    try:
        match = resolver.resolve(path)
    except Resolver404:
        return _finish(request, auth.exception(404, 'NotFound', 'Unknown OGC API path'), path)
    auth.set_current_user(getattr(request, 'user', None))
    try:
        response = match.func(request, *match.args, **match.kwargs)
    finally:
        auth.set_current_user(None)
    if response.headers.get('Location', '').endswith('/jobs/None'):
        del response['Location']      # a read-only what-if ran without a job (ogcapi/manager.py)
    return _finish(request, response, path)


urlpatterns = [
    re_path(r'^(?P<rest>.*)$', ogc_dispatch, name='ogc'),
]
