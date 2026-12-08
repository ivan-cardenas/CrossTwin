# settings_test.py  — add to your project root
from .settings import *

TEST_RUNNER = 'DigitalTwin.test_runner.PostGISTestRunner'

DATABASES = {
    'default': {**DATABASES['default']
                }

}

# The per-request query-stats line (core/middleware.py) is noise in test output
LOGGING["loggers"]["crosstwin.querystats"]["level"] = "WARNING"
# No calls to Open-Meteo from tests (weather/live.py); tests that need it mock it.
LIVE_WEATHER = False
# Edited DSM COGs are written synchronously: a worker thread cannot see a TestCase transaction.
DSM_EDIT_BACKGROUND = False
DEGURBA_BACKGROUND = False
# No COG export after every accessibility recompute; the raster tests switch it on and mock the export.
ACCESSIBILITY_RASTER = False
# Rate limiting would make long test runs flaky (one client address); its tests switch it on.
RATE_LIMIT_ENABLED = False

# Each test process keeps its own cache: with --parallel a shared Redis (REDIS_URL) would let the workers,
# and a running dev server, read each other's layer versions and rate-limit counters.
CACHES = {name: {**conf, "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                 "LOCATION": f"test-{name}"} for name, conf in CACHES.items()}
for _conf in CACHES.values():
    _conf.pop("KEY_PREFIX", None)
# Password hashing at production strength (PBKDF2, ~1M iterations) costs ~1 s per created user or login;
# tests do not need it.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
