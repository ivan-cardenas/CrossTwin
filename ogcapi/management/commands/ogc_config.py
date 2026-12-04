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

from core.utils import RASTER_REGISTRY, VECTOR_REGISTRY
from ogcapi import catalogue, naming
from ogcapi.config import API_VERSION, DEFAULT_CONFIG, DEFAULT_OPENAPI, base_config

CRS84 = 'http://www.opengis.net/def/crs/OGC/1.3/CRS84'
# CRSs offered next to the storage CRS (RD New): WGS84 lat/lon, Web Mercator and
# ETRS89 (EPSG:4258, the CRS the NL API Strategie API-39 prefers).
EXTRA_CRS = (4326, 3857, 4258)
TILE_ZOOM = (0, 20)   # vector tiles are cut on the fly (ST_AsMVT) for these zoom levels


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
        epsg_uri(c) for c in EXTRA_CRS if c != srid]
    title = capfirst(str(model._meta.verbose_name_plural))
    description = first_paragraph(model) or title
    provider = {
        'type': 'feature',
        'name': 'ogcapi.provider.CrossTwinProvider',   # PostgreSQL, PostGIS-built + cached pages
        'data': db_block(),
        'id_field': model._meta.pk.column,
        'table': model._meta.db_table,
        'geom_field': geom.column,
        'storage_crs': epsg_uri(srid),
        'crs': crs_list,
    }
    tiles = {
        'type': 'tile',
        'name': 'MVT-postgresql',
        'data': db_block(),
        'id_field': model._meta.pk.column,
        'table': model._meta.db_table,
        'geom_field': geom.column,
        'storage_crs': epsg_uri(srid),
        'options': {'zoom': {'min': TILE_ZOOM[0], 'max': TILE_ZOOM[1]}},
        'format': {'name': 'pbf', 'mimetype': 'application/vnd.mapbox-vector-tile'},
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
        'providers': [provider, tiles],
    }


def newest_row_date(model):
    """ISO date of the newest ``last_updated`` of the model's rows, or None (no such field or no rows)."""
    from django.db.models import Max
    try:
        model._meta.get_field('last_updated')
    except Exception:
        return None
    value = model._default_manager.aggregate(m=Max('last_updated'))['m']
    return value.date().isoformat() if hasattr(value, 'date') else (value.isoformat() if value else None)


def catalogue_resource(path, bbox):
    """The ``catalogue`` collection (OGC API Records) over the TinyDB file."""
    return {
        'type': 'collection',
        'title': {'en': 'CrossTwin catalogue'},
        'description': {'en': 'Records (DCAT-AP-NL) of the datasets, methods and cited sources '
                              'published by this API.'},
        'keywords': {'en': ['catalogue', 'DCAT-AP-NL']},
        'extents': {'spatial': {'bbox': bbox, 'crs': CRS84}},
        'providers': [{'type': 'record', 'name': 'TinyDBCatalogue', 'data': str(path),
                       'id_field': 'externalId', 'title_field': 'title'}],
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
        keys = {}
        for key in sorted(VECTOR_REGISTRY):
            model = VECTOR_REGISTRY[key]
            if is_filtered_proxy(model):
                skipped.append(key)
                continue
            extent = None if opts['no_extent'] else layer_extent_wgs84(model)
            cfg['resources'][naming.collection_id(key)] = feature_resource(
                key, model, extent)
            keys[naming.collection_id(key)] = key

        out_dir = Path(opts['output_dir']) if opts['output_dir'] else Path(DEFAULT_CONFIG).parent
        out = out_dir / Path(DEFAULT_CONFIG).name
        # Job store of the async processes (ogcapi.models.Job owns the table: run migrate before this
        # command, pygeoapi would otherwise create its own). Results are files under jobs/.
        jobs_dir = out_dir / 'jobs'
        jobs_dir.mkdir(parents=True, exist_ok=True)
        cfg['server']['manager'] = {'name': 'ogcapi.manager.CrossTwinManager', 'connection': db_block(),
                                    'output_dir': str(jobs_dir)}
        processes = self.add_processes(cfg)
        self.write_catalogue(cfg, keys, out_dir, with_dates=not opts['no_extent'], processes=processes)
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
        from ogcapi import openapi_fix
        from ogcapi.processes import WRITE_PROCESS_IDS
        oas = openapi_fix.apply(get_oas(live), WRITE_PROCESS_IDS)
        oas_path = out_dir / Path(DEFAULT_OPENAPI).name
        with open(oas_path, 'w', encoding='utf8') as fh:
            json.dump(oas, fh, sort_keys=True, indent=1)
        self.stdout.write(f'OpenAPI -> {oas_path}')

    def add_processes(self, cfg):
        """One ``type: process`` resource per ogcapi.processes.PROCESSORS entry; returns [(metadata, DAG edges)]."""
        import importlib

        from ogcapi.processes import PROCESSORS

        described = []
        for pid, dotted in sorted(PROCESSORS.items()):
            module, _, name = dotted.rpartition('.')
            cls = getattr(importlib.import_module(module), name)
            assert cls.metadata_def['id'] == pid, f'{dotted} describes {cls.metadata_def["id"]}, not {pid}'
            cfg['resources'][pid] = {'type': 'process', 'processor': {'name': dotted}}
            described.append((cls.metadata_def, catalogue.dag_edges(*cls.documented_functions())))
        return described

    def write_catalogue(self, cfg, keys, out_dir, with_dates, processes=()):
        """catalogue.tinydb with one Records record per dataset/raster/reference + its collection."""
        from tinydb import TinyDB

        from core.data_sources import REFERENCES
        from importer.external_catalog import EXTERNAL_DATA_CATALOG
        from tools.data_sources import endpoint

        meta = cfg['metadata']
        defaults = {'license': meta['license'], 'publisher': meta['provider']}
        models = {**VECTOR_REGISTRY, **RASTER_REGISTRY}
        records = catalogue.build_records(
            cfg['resources'], keys, RASTER_REGISTRY, f"{cfg['server']['url']}/v{API_VERSION.split('.')[0]}", defaults,
            EXTERNAL_DATA_CATALOG, endpoint, REFERENCES,
            modified_of=(lambda key: newest_row_date(models[key])) if with_dates else (lambda key: None),
            processes=processes, tiler_url=settings.TITILER_BASE_URL.rstrip('/'))
        path = out_dir / 'catalogue.tinydb'
        out_dir.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.unlink()
        with TinyDB(path, sort_keys=True, indent=1) as db:
            db.insert_multiple(records)
        boxes = [r['extents']['spatial']['bbox'] for r in cfg['resources'].values() if 'extents' in r]
        bbox = ([min(b[0] for b in boxes), min(b[1] for b in boxes),
                 max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else [-180, -90, 180, 90])
        cfg['resources'][catalogue.CATALOGUE_ID] = catalogue_resource(path, bbox)
        self.stdout.write(f'{len(records)} catalogue records -> {path}')
