"""pygeoapi feature provider that reads a collection the way the map does.

pygeoapi's stock PostgreSQL provider loads every row through SQLAlchemy and
converts each geometry with shapely in Python on every request. The map's own
endpoint (``mainMap/views.py::model_geojson``) avoids that: PostGIS builds the
GeoJSON text itself and the result is cached per layer version
(``core/cache.py``). This provider gives ``/ogc/v1/collections/<id>/items`` the
same two properties, without changing what the OGC response contains:

- the same features pygeoapi would return: ``id`` from the id field, the
  table's columns (raw values, foreign keys as ids) as properties, the same
  ordering (id), ``limit``/``offset``, ``numberMatched`` unless ``count`` is off,
  and the same bbox rule (intersects the envelope, given in storage CRS);
- ``Cache`` entries are keyed by ``layer_version(model)``, so every write path
  that invalidates the map's GeoJSON (``bump_layer_version``) invalidates these.

Anything beyond a plain page of features (property filters, CQL, ``q``,
datetime, ``sortby``, ``properties=``, ``skip_geometry``, ``resulttype=hits``,
an axis-swapped output CRS, a table too wide for ``json_build_object``) goes to
the stock implementation, so behaviour never depends on the fast path.
"""
import json
import logging

from pygeoapi.provider.sql import PostgreSQLProvider

LOGGER = logging.getLogger(__name__)

CRS84_URI = 'http://www.opengis.net/def/crs/OGC/1.3/CRS84'
# json_build_object takes at most 100 arguments (50 key/value pairs).
MAX_PROPERTIES = 50
# Decimals kept per coordinate: ~1 cm in degrees, 1 mm in a projected CRS.
PRECISION_DEGREES = 7
PRECISION_METRES = 3
GEOJSON_CACHE_ALIAS = 'geojson'
CACHE_TTL = 120
CACHE_MAX_BYTES = 8 * 1024 * 1024


def output_srid(crs_transform_spec, storage_srid):
    """SRID the response geometries must be in, or None when the fast path cannot give it.

    ``crs=`` omitted means CRS84 (lon/lat), which is also what the map uses. EPSG:4326
    would need lat/lon axis order and goes to the stock provider.
    """
    if crs_transform_spec is None:
        return storage_srid
    uri = crs_transform_spec.target_crs_uri
    if uri == CRS84_URI:
        return 4326
    if uri.endswith('/EPSG/0/3857'):
        return 3857
    if uri.endswith(f'/EPSG/0/{storage_srid}'):
        return storage_srid
    return None


class CrossTwinProvider(PostgreSQLProvider):
    """``PostgreSQLProvider`` with a PostGIS-built, version-cached ``/items`` page."""

    def __init__(self, provider_def):
        super().__init__(provider_def)
        from core.utils import VECTOR_REGISTRY
        self._model = next((m for m in VECTOR_REGISTRY.values()
                            if m._meta.db_table == self.table), None)

    def query(self, offset=0, limit=10, resulttype='results', bbox=[], datetime_=None,
              properties=[], sortby=[], select_properties=[], skip_geometry=False,
              q=None, filterq=None, crs_transform_spec=None, **kwargs):
        plain = (resulttype == 'results' and not (datetime_ or properties or sortby
                                                  or select_properties or skip_geometry
                                                  or q or filterq))
        srid = None
        if plain and self._model is not None:
            from pygeoapi.crs import get_srid
            srid = output_srid(crs_transform_spec, get_srid(self.storage_crs))
        if srid is None or len(self.fields) > MAX_PROPERTIES:
            return super().query(
                offset=offset, limit=limit, resulttype=resulttype, bbox=bbox,
                datetime_=datetime_, properties=properties, sortby=sortby,
                select_properties=select_properties, skip_geometry=skip_geometry,
                q=q, filterq=filterq, crs_transform_spec=crs_transform_spec, **kwargs)
        return self._fast_page(offset, limit, bbox, srid)

    def _fast_page(self, offset, limit, bbox, srid):
        from core.cache import get_cache, layer_version
        from pygeoapi.crs import get_srid

        storage_srid = get_srid(self.storage_crs)
        bbox_key = ','.join(repr(float(v)) for v in bbox) if bbox else 'all'
        key = (f'ogcitems:{self._model._meta.label}:{layer_version(self._model)}:'
               f'{bbox_key}:{srid}:{int(offset)}:{int(limit)}:{int(bool(self.count))}')
        cache = get_cache(GEOJSON_CACHE_ALIAS)
        body = cache.get(key)
        if body is None:
            sql, params = self._sql(offset, limit, bbox, srid, storage_srid)
            # pygeoapi's own connection pool, like every other provider read (no Django query).
            raw = self._engine.raw_connection()
            try:
                with raw.cursor() as cursor:
                    cursor.execute(sql, params)
                    body = cursor.fetchone()[0]
            finally:
                raw.close()
            if len(body) <= CACHE_MAX_BYTES:
                cache.set(key, body, CACHE_TTL)
        return json.loads(body)

    def _sql(self, offset, limit, bbox, srid, storage_srid):
        q = '"{}"'.format
        pairs = ', '.join(f"'{name}', t.{q(name)}" for name in self.fields if name != self.geom)
        props = f'json_build_object({pairs})' if pairs else "'{}'::json"
        precision = PRECISION_DEGREES if srid == 4326 else PRECISION_METRES
        geom = f't.{q(self.geom)}'
        if srid != storage_srid:
            geom = f'ST_Transform({geom}, %s)'
        where, where_params = '', []
        if bbox:
            where = f'WHERE ST_Intersects(t.{q(self.geom)}, ST_MakeEnvelope(%s, %s, %s, %s, %s))'
            where_params = [*bbox, storage_srid]
        table = f'{q(self.table)} t'
        matched, matched_params = "", []
        if self.count:
            matched = f", 'numberMatched', (SELECT count(*) FROM {table} {where})"
            matched_params = where_params
        sql = f"""
            SELECT json_build_object(
                'type', 'FeatureCollection',
                'features', COALESCE(json_agg(f.feature ORDER BY f.ord), '[]'::json),
                'numberReturned', count(*){matched}
            )::text
            FROM (
                SELECT t.{q(self.id_field)} AS ord, json_build_object(
                    'type', 'Feature',
                    'id', t.{q(self.id_field)},
                    'geometry', ST_AsGeoJSON({geom}, {precision})::json,
                    'properties', {props}
                ) AS feature
                FROM {table} {where}
                ORDER BY t.{q(self.id_field)} OFFSET %s LIMIT %s
            ) f
        """
        # Placeholder order in the text: numberMatched subquery, SELECT geometry, WHERE, OFFSET/LIMIT.
        params = [*matched_params]
        if srid != storage_srid:
            params.append(srid)
        params += [*where_params, int(offset), int(limit)]
        return sql, params
