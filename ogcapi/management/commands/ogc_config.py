"""Generate the pygeoapi config and OpenAPI document from the model registry.

    uv run python manage.py ogc_config [--no-extent] [--no-openapi]

Writes ``ogcapi/generated/pygeoapi-config.yml`` (one feature collection per
``core.utils.VECTOR_REGISTRY`` entry) and ``ogcapi/generated/openapi.json``.
Database credentials are written as ``${DATABASE_*}`` placeholders that
pygeoapi expands from the environment, so no secret lands on disk.
Same registry (and data, for the extents) -> same files.
"""
import json
from pathlib import Path

import yaml
from django.conf import settings
from django.contrib.gis.db import models as gis_models
from django.core.management.base import BaseCommand
from django.utils.text import capfirst

from core.utils import VECTOR_REGISTRY
from ogcapi import naming
from ogcapi.config import DEFAULT_CONFIG, DEFAULT_OPENAPI, base_config

CRS84 = 'http://www.opengis.net/def/crs/OGC/1.3/CRS84'


def epsg_uri(code):
    return f'http://www.opengis.net/def/crs/EPSG/0/{code}'


def first_paragraph(model):
    """First paragraph of the model docstring, whitespace-collapsed."""
    doc = (model.__doc__ or '').strip()
    # Django fills __doc__ with the signature when the class has no docstring.
    if not doc or doc.startswith(model.__name__ + '('):
        return ''
    return ' '.join(doc.split('\n\n')[0].split())


def is_filtered_proxy(model):
    """A proxy whose manager filters rows (e.g. housing.ResidentialProperty).

    pygeoapi would read the parent's whole table, leaking rows the layer
    excludes, so these are not published (no static row filter in pygeoapi).
    """
    return model._meta.proxy and bool(model._default_manager.all().query.where)


def geometry_field(model):
    return next(f for f in model._meta.get_fields()
                if isinstance(f, gis_models.GeometryField))


def db_block():
    """Connection data as ``${ENV}`` placeholders (never the secret itself)."""
    return {
        'host': '${DATABASE_HOST:-localhost}',
        'port': '${DATABASE_PORT:-5432}',
        'dbname': '${DATABASE_NAME}',
        'user': '${DATABASE_USER}',
        'password': '${DATABASE_PASSWORD}',
        'search_path': ['public'],
    }


def feature_resource(key, model, extent):
    geom = geometry_field(model)
    srid = geom.srid
    crs_list = [CRS84, epsg_uri(srid)] + [
        epsg_uri(c) for c in (4326, 3857) if c != srid]
    title = capfirst(str(model._meta.verbose_name_plural))
    description = first_paragraph(model) or title
    provider = {
        'type': 'feature',
        'name': 'PostgreSQL',
        'data': db_block(),
        'id_field': model._meta.pk.column,
        'table': model._meta.db_table,
        'geom_field': geom.column,
        'storage_crs': epsg_uri(srid),
        'crs': crs_list,
    }
    if key in naming.LARGE_COLLECTIONS:
        provider['count'] = False
    spatial = {'crs': CRS84}
    if extent:
        spatial['bbox'] = list(extent)
    else:
        spatial['bbox'] = [-180, -90, 180, 90]
    return {
        'type': 'collection',
        'title': {'en': title},
        'description': {'en': description},
        'keywords': {'en': [model._meta.app_label, model._meta.object_name]},
        'extents': {'spatial': spatial},
        'providers': [provider],
    }


class Command(BaseCommand):
    help = 'Generate ogcapi/generated/pygeoapi-config.yml and openapi.json'

    def add_arguments(self, parser):
        parser.add_argument('--no-extent', action='store_true',
                            help='Skip the per-layer ST_Extent queries (world bbox).')
        parser.add_argument('--output-dir', default=None,
                            help='Directory for the generated files (default ogcapi/generated).')
        parser.add_argument('--no-openapi', action='store_true',
                            help='Only write the YAML config.')

    def handle(self, *args, **opts):
        from mainMap.views import layer_extent_wgs84

        cfg = base_config()
        skipped = []
        for key in sorted(VECTOR_REGISTRY):
            model = VECTOR_REGISTRY[key]
            if is_filtered_proxy(model):
                skipped.append(key)
                continue
            extent = None if opts['no_extent'] else layer_extent_wgs84(model)
            cfg['resources'][naming.collection_id(key)] = feature_resource(
                key, model, extent)

        out_dir = Path(opts['output_dir']) if opts['output_dir'] else Path(DEFAULT_CONFIG).parent
        out = out_dir / Path(DEFAULT_CONFIG).name
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, 'w', encoding='utf8') as fh:
            yaml.safe_dump(cfg, fh, sort_keys=True, allow_unicode=True,
                           default_flow_style=False)
        self.stdout.write(f'{len(cfg["resources"])} collections -> {out}')
        for key in skipped:
            self.stdout.write(self.style.WARNING(
                f'skipped {key}: proxy with a filtering manager'))

        if opts['no_openapi']:
            return
        from pygeoapi.config import validate_config
        from pygeoapi.openapi import get_oas

        # Expand ${ENV} placeholders the same way the server does.
        from pygeoapi.util import yaml_load
        with open(out, encoding='utf8') as fh:
            live = yaml_load(fh)
        validate_config(live)
        oas = get_oas(live)
        oas_path = out_dir / Path(DEFAULT_OPENAPI).name
        with open(oas_path, 'w', encoding='utf8') as fh:
            json.dump(oas, fh, sort_keys=True, indent=1)
        self.stdout.write(f'OpenAPI -> {oas_path}')
