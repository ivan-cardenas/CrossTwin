"""Shared fixture: generate a config for the test database and point pygeoapi at it.

pygeoapi's PostgreSQL provider opens its own connection, so it only sees rows
that are *committed* in the test database. The base is therefore a
``SimpleTestCase`` (autocommit, no wrapping transaction): tests create their
rows in ``setUpClass`` and must delete them in ``tearDownClass``.
"""
import os
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings

from ogcapi import config as ogc_config
from ogcapi import urls as ogc_urls


class OgcApiMixin:
    """Generates config + OpenAPI once per class, into a temp dir."""

    databases = {'default'}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tmp = tempfile.TemporaryDirectory()
        db = connection.settings_dict
        cls._env = mock.patch.dict(os.environ, {
            'DATABASE_NAME': db['NAME'],
            'DATABASE_USER': db.get('USER') or '',
            'DATABASE_PASSWORD': db.get('PASSWORD') or '',
            'DATABASE_HOST': db.get('HOST') or 'localhost',
            'DATABASE_PORT': str(db.get('PORT') or 5432),
            'PYGEOAPI_CONFIG': str(Path(cls._tmp.name) / 'pygeoapi-config.yml'),
            'PYGEOAPI_OPENAPI': str(Path(cls._tmp.name) / 'openapi.json'),
        })
        cls._env.start()
        call_command('ogc_config', output_dir=cls._tmp.name, stdout=StringIO())
        cls._settings = override_settings(
            PYGEOAPI_CONFIG=ogc_config.lazy_config(),
            OPENAPI_DOCUMENT=ogc_config.lazy_openapi(),
            API_RULES=ogc_config.lazy_api_rules(),
        )
        cls._settings.enable()
        ogc_urls._inner_resolver.cache_clear()

    @classmethod
    def tearDownClass(cls):
        cls._settings.disable()
        ogc_urls._inner_resolver.cache_clear()
        cls._env.stop()
        cls._tmp.cleanup()
        super().tearDownClass()

    def get_json(self, path, **extra):
        response = self.client.get('/ogc/v1' + path, **extra)
        return response, (response.json() if response.content else None)


class OgcApiTestCase(OgcApiMixin, SimpleTestCase):
    """Autocommit: for tests that read rows through pygeoapi's own connection (Features, Records)."""


class OgcApiDbTestCase(OgcApiMixin, TestCase):
    """Per-test transaction: for processes, which run on Django's connection and may create rows freely."""
