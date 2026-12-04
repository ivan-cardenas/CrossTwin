"""core/checks.py: `check --deploy` warns about rate limits that would misbehave in production."""
from django.test import SimpleTestCase, override_settings

from core.checks import rate_limit_deployment

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
SHARED = {'default': {'BACKEND': 'django.core.cache.backends.redis.RedisCache', 'LOCATION': 'redis://x'}}
PROXY = ('HTTP_X_FORWARDED_PROTO', 'https')


def ids():
    return [issue.id for issue in rate_limit_deployment(None)]


class RateLimitDeploymentChecks(SimpleTestCase):
    @override_settings(RATE_LIMIT_ENABLED=True, CACHES=LOCMEM, RATE_LIMIT_IP_HEADER='')
    def test_local_cache_warns_without_a_proxy(self):
        self.assertEqual(ids(), ['crosstwin.W002'])

    @override_settings(RATE_LIMIT_ENABLED=True, CACHES=LOCMEM, RATE_LIMIT_IP_HEADER='', SECURE_PROXY_SSL_HEADER=PROXY)
    def test_proxy_without_ip_header_and_local_cache_warn_twice(self):
        self.assertEqual(ids(), ['crosstwin.W001', 'crosstwin.W002'])

    @override_settings(RATE_LIMIT_ENABLED=True, CACHES=SHARED, RATE_LIMIT_IP_HEADER='HTTP_X_FORWARDED_FOR',
                       SECURE_PROXY_SSL_HEADER=PROXY)
    def test_properly_configured_is_clean(self):
        self.assertEqual(ids(), [])

    @override_settings(RATE_LIMIT_ENABLED=False, CACHES=LOCMEM, SECURE_PROXY_SSL_HEADER=PROXY, RATE_LIMIT_IP_HEADER='')
    def test_nothing_to_say_when_limiting_is_off(self):
        self.assertEqual(ids(), [])
