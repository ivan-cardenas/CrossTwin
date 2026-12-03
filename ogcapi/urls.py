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


@lru_cache(maxsize=1)
def _inner_resolver():
    from pygeoapi.django_ import urls as pygeoapi_urls  # heavy import, once
    patterns = pygeoapi_urls.urlpatterns
    if settings.API_RULES.get_url_prefix():
        patterns = patterns[0].url_patterns  # the routes inside path('^v1/', ...)
    return URLResolver(RegexPattern(r'^/'), patterns)


# csrf_exempt: sync what-if processes are open POSTs for API clients. Phase 4's
# auth wrapper re-enforces CSRF + is_staff on the write processes.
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
    try:
        match = resolver.resolve('/' + rest.lstrip('/'))
    except Resolver404:
        raise Http404('Unknown OGC API path')
    return match.func(request, *match.args, **match.kwargs)


urlpatterns = [
    re_path(r'^(?P<rest>.*)$', ogc_dispatch, name='ogc'),
]
