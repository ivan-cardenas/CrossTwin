"""Light-weight loaders for the pygeoapi configuration.

``DigitalTwin/settings.py`` exposes ``PYGEOAPI_CONFIG``, ``OPENAPI_DOCUMENT``
and ``API_RULES`` (the names ``pygeoapi.django_.views`` reads). pygeoapi pulls
in numpy/shapely/pyproj, so everything here is lazy: nothing from pygeoapi is
imported until the first ``/ogc/`` request (CLAUDE.md: no heavy imports at
startup / in the URLconf).

``base_config()`` is the single source of the server + metadata block. It is
used as the fallback when ``ogcapi/generated/pygeoapi-config.yml`` has not been
generated yet, and by the ``ogc_config`` command (Phase 1) as its starting point.
"""
import json
from pathlib import Path

GENERATED_DIR = Path(__file__).resolve().parent / 'generated'
DEFAULT_CONFIG = GENERATED_DIR / 'pygeoapi-config.yml'
DEFAULT_OPENAPI = GENERATED_DIR / 'openapi.json'

# Version of the published OGC API (not of pygeoapi). Gives the /ogc/v1 prefix
# via ``url_prefix: 'v{api_major}'`` and the ``API-Version`` response header.
API_VERSION = '1.1.0'   # semantic version, history in docs/API_CHANGELOG.md


def base_config(base_url=None):
    """Server + metadata block, built only from ``settings.OGC_API`` (env-driven).

    The NL API Design Rules switches (version prefix, strict slashes, version
    header) are fixed by the standard, not by deployment, so they stay here.
    """
    from urllib.parse import urlparse

    from django.conf import settings

    cfg = settings.OGC_API
    base_url = (base_url or settings.OGC_API_BASE_URL).rstrip('/')
    parsed = urlparse(base_url)
    lang = cfg['LANGUAGE']
    return {
        'server': {
            'bind': {'host': parsed.hostname or '127.0.0.1',
                     'port': parsed.port or (443 if parsed.scheme == 'https' else 80)},
            'url': base_url,
            'mimetype': 'application/json; charset=UTF-8',
            'encoding': 'utf-8',
            'language': lang,
            'cors': cfg['CORS'],
            'pretty_print': False,
            # CrossTwin chrome for the HTML views (overrides pygeoapi's _base.html only)
            'templates': {'path': str(Path(__file__).resolve().parent / 'templates')},
            'limits': {'default_items': cfg['DEFAULT_ITEMS'],
                       'max_items': cfg['MAX_ITEMS']},
            'map': {'url': cfg['MAP_TILES_URL'],
                    'attribution': cfg['MAP_ATTRIBUTION']},
            'api_rules': {
                'api_version': API_VERSION,
                'url_prefix': 'v{api_major}',
                'strict_slashes': True,
                'version_header': 'API-Version',
            },
        },
        'logging': {'level': cfg['LOG_LEVEL']},
        'metadata': {
            'identification': {
                'title': {'en': cfg['TITLE']},
                'description': {'en': cfg['DESCRIPTION']},
                'keywords': {'en': cfg['KEYWORDS']},
                'keywords_type': 'theme',
                'terms_of_service': cfg['TERMS_URL'],
                'url': cfg['HOME_URL'],
            },
            'license': {'name': cfg['LICENSE_NAME'], 'url': cfg['LICENSE_URL']},
            'provider': {'name': cfg['PROVIDER_NAME'], 'url': cfg['HOME_URL']},
            'contact': {'name': cfg['PROVIDER_NAME']},
        },
        'resources': {},
    }


def _read_config():
    import os
    path = Path(os.environ.get('PYGEOAPI_CONFIG') or DEFAULT_CONFIG)
    if path.exists():
        from pygeoapi.util import yaml_load  # expands ${ENV_VAR} (DB credentials)
        with open(path, encoding='utf8') as fh:
            return yaml_load(fh)
    return base_config()


def _read_openapi():
    import os
    path = Path(os.environ.get('PYGEOAPI_OPENAPI') or DEFAULT_OPENAPI)
    if path.exists():
        with open(path, encoding='utf8') as fh:
            return json.load(fh)
    from django.conf import settings
    return {'openapi': '3.0.2',
            'info': {'title': settings.OGC_API['TITLE'], 'version': API_VERSION},
            'paths': {}}


def _build_api_rules():
    from pygeoapi.util import get_api_rules  # heavy: first /ogc/ request only
    return get_api_rules(_read_config())


class LazyDict(dict):
    """A real ``dict`` (so ``json.dumps`` works) filled on first access.

    Reading the generated YAML/JSON (and importing pygeoapi for the API rules)
    is deferred until the first ``/ogc/`` request instead of every Django start.
    """

    def __init__(self, loader):
        super().__init__()
        self._loader = loader

    def _load(self):
        loader, self._loader = self._loader, None
        if loader is not None:
            dict.update(self, loader())

    def _wrap(name):  # noqa: N805 - builds the forwarding methods below
        base = getattr(dict, name)

        def method(self, *args, **kwargs):
            self._load()
            return base(self, *args, **kwargs)
        method.__name__ = name
        return method

    for _name in ('__getitem__', '__setitem__', '__delitem__', '__contains__',
                  '__iter__', '__len__', '__eq__', '__repr__', 'get', 'keys',
                  'values', 'items', 'copy', 'pop', 'popitem', 'setdefault',
                  'update', 'clear'):
        locals()[_name] = _wrap(_name)
    del _name, _wrap


class LazyApiRules:
    """``settings.API_RULES`` stand-in: builds the pydantic model on first use."""

    _rules = None

    def __getattr__(self, name):
        if LazyApiRules._rules is None:
            LazyApiRules._rules = _build_api_rules()
        return getattr(LazyApiRules._rules, name)


def lazy_config():
    return LazyDict(_read_config)


def lazy_openapi():
    return LazyDict(_read_openapi)


def lazy_api_rules():
    return LazyApiRules()


def strict_slashes():
    """Plain bool for ``APPEND_SLASH``; runs while settings are still loading.

    Must not touch ``django.conf.settings`` (so no ``base_config()``): the NL API
    Design Rules fix strict slashes on, a generated config may only restate it.
    """
    import os
    import yaml
    path = Path(os.environ.get('PYGEOAPI_CONFIG') or DEFAULT_CONFIG)
    if path.exists():
        with open(path, encoding='utf8') as fh:
            rules = ((yaml.safe_load(fh) or {}).get('server') or {}).get('api_rules') or {}
        return bool(rules.get('strict_slashes', True))
    return True
