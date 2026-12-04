"""Deployment checks: ``uv run python manage.py check --deploy``.

The rate limits (core/ratelimit.py) work out of the box on ``runserver`` but need two
production settings; without them they silently misbehave, so say so.
"""
from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security, deploy=True)
def rate_limit_deployment(app_configs, **kwargs):
    rates = (settings.OGC_API.get('RATE_DEFAULT'), settings.OGC_API.get('RATE_PROCESSES'))
    if not settings.RATE_LIMIT_ENABLED or not any(rates):
        return []
    issues = []
    behind_proxy = bool(getattr(settings, 'SECURE_PROXY_SSL_HEADER', None))
    if behind_proxy and not settings.RATE_LIMIT_IP_HEADER:
        issues.append(Warning(
            'Behind a proxy the rate limits count the proxy\'s address: all visitors share one budget '
            'and get 429 together once it is used up.',
            hint='Set RATE_LIMIT_IP_HEADER (e.g. HTTP_X_FORWARDED_FOR, a header your proxy sets) and '
                 'RATE_LIMIT_TRUSTED_PROXIES (how many of your proxies append to it).',
            id='crosstwin.W001'))
    if settings.CACHES['default']['BACKEND'].endswith('LocMemCache'):
        issues.append(Warning(
            'The rate-limit counters (and the layer versions behind the GeoJSON caches) live in each '
            'worker process: with several workers the real limit is a multiple of the configured one.',
            hint='Set REDIS_URL to share the default cache between workers (needs `uv add redis`).',
            id='crosstwin.W002'))
    return issues
