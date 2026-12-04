"""Fixed-window rate limiting on the Django cache (NL API Strategie API-44/45).

    result = ratelimit.hit('ogc-processes', request, '30/m')

Counts requests per client and scope in fixed windows; answers with the
``X-Rate-Limit-Limit`` / ``-Remaining`` / ``-Reset`` headers (Reset = seconds left
in the window) and, once exceeded, 429 with ``Retry-After``. Logged-in staff are
exempt (they are the ones who run the expensive writers).

The cache is per process with the default ``LocMemCache``: with several workers the
effective limit is per worker, so point the ``default`` cache at a shared backend
(Redis) in production, as for the layer-version cache (settings.py CACHES).
Behind a reverse proxy every request has the proxy's address, so all visitors would
share one budget: set ``RATE_LIMIT_IP_HEADER`` (e.g. ``HTTP_X_FORWARDED_FOR``) and
``RATE_LIMIT_TRUSTED_PROXIES`` (how many proxies of yours append to it, default 1).
The client is the address that many entries from the *right* of the header: a client
can put anything at the left, but each trusted proxy appends the address it saw, so the
rightmost entries are the ones we can trust. ``manage.py check --deploy`` warns when this
or the shared cache is missing (core/checks.py).
"""
import ipaddress
import re
import time
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import caches

_RATE = re.compile(r'^\s*(\d+)\s*/\s*(\d*)\s*([smhd])\s*$')
_SECONDS = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}
HEADER_LIMIT = 'X-Rate-Limit-Limit'
HEADER_REMAINING = 'X-Rate-Limit-Remaining'
HEADER_RESET = 'X-Rate-Limit-Reset'


@dataclass(frozen=True)
class Result:
    allowed: bool
    limit: int
    remaining: int
    reset: int          # seconds until the window ends

    def headers(self):
        headers = {HEADER_LIMIT: str(self.limit), HEADER_REMAINING: str(self.remaining),
                   HEADER_RESET: str(self.reset)}
        if not self.allowed:
            headers['Retry-After'] = str(self.reset)
        return headers


def parse_rate(spec):
    """``'60/m'`` -> (60, 60); ``'10/30s'`` -> (10, 30). ValueError for anything else."""
    match = _RATE.match(spec or '')
    if not match or int(match.group(1)) < 1:
        raise ValueError(f'Invalid rate {spec!r}: use <count>/<n><unit>, e.g. 60/m, 10/30s, 1000/h')
    return int(match.group(1)), int(match.group(2) or 1) * _SECONDS[match.group(3)]


def forwarded_client(value, trusted_proxies=1):
    """The client address in an ``X-Forwarded-For``-style list, or None.

    Counted from the right: ``trusted_proxies`` proxies of ours each appended the address
    they saw, so the entry that many places from the right is the one our outermost proxy
    saw. Entries a client prepended are to the left and never used. None when the list is
    shorter than that (misconfigured proxy count) or the entry is not an IP address.
    """
    addresses = [part.strip() for part in value.split(',') if part.strip()]
    if trusted_proxies < 1 or len(addresses) < trusted_proxies:
        return None
    candidate = addresses[-trusted_proxies]
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def client_id(request):
    header = getattr(settings, 'RATE_LIMIT_IP_HEADER', '')
    if header:
        forwarded = forwarded_client(request.META.get(header, ''),
                                     getattr(settings, 'RATE_LIMIT_TRUSTED_PROXIES', 1))
        if forwarded:
            return forwarded
    return request.META.get('REMOTE_ADDR', 'unknown')


def exempt(request):
    user = getattr(request, 'user', None)
    return bool(user is not None and user.is_authenticated and user.is_staff)


def hit(scope, request, spec):
    """Count this request; the Result, or None when limiting is off, ``spec`` is empty or the user is staff."""
    if not getattr(settings, 'RATE_LIMIT_ENABLED', True) or not spec or exempt(request):
        return None
    limit, window = parse_rate(spec)
    now = time.time()
    start = int(now // window) * window
    key = f'ratelimit:{scope}:{client_id(request)}:{window}:{start}'
    cache = caches['default']
    cache.add(key, 0, timeout=window + 1)
    try:
        count = cache.incr(key)
    except ValueError:        # the entry expired between add and incr
        cache.set(key, 1, timeout=window + 1)
        count = 1
    reset = max(1, int(start + window - now))
    return Result(allowed=count <= limit, limit=limit, remaining=max(0, limit - count), reset=reset)
