from django.contrib.gis.geos import MultiPolygon, Polygon
from django.conf import settings
from django.db import connection
from django.test.utils import CaptureQueriesContext

from administrative.models import Province
from core.utils import VECTOR_REGISTRY
from ogcapi import naming
from ogcapi.config import API_VERSION
from ogcapi.management.commands.ogc_config import is_filtered_proxy
from ogcapi.tests.base import OgcApiTestCase

CRS28992 = 'http://www.opengis.net/def/crs/EPSG/0/28992'
CRS84 = 'http://www.opengis.net/def/crs/OGC/1.3/CRS84'


def published_ids():
    return {naming.collection_id(k) for k, m in VECTOR_REGISTRY.items()
            if not is_filtered_proxy(m)}


class NamingTests(OgcApiTestCase):
    def test_collection_id_is_lowercase_dash(self):
        self.assertEqual(naming.collection_id('builtup.Building'), 'builtup-building')

    def test_ids_are_unique(self):
        ids = [naming.collection_id(k) for k in VECTOR_REGISTRY]
        self.assertEqual(len(ids), len(set(ids)))

    def test_inverse(self):
        self.assertEqual(naming.registry_key('builtup-building', VECTOR_REGISTRY),
                         'builtup.Building')


class CommonTests(OgcApiTestCase):
    def test_landing_page_and_version_header(self):
        r, body = self.get_json('')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['API-Version'], API_VERSION)
        rels = {link['rel'] for link in body['links']}
        self.assertTrue({'self', 'conformance', 'data', 'service-desc'} <= rels)

    def test_conformance_declares_core_and_features(self):
        r, body = self.get_json('/conformance')
        self.assertEqual(r.status_code, 200)
        conf = ' '.join(body['conformsTo'])
        for part in ('ogcapi-common-1/1.0/conf/core', 'ogcapi-features-1/1.0/conf/core',
                     'ogcapi-features-1/1.0/conf/geojson', 'ogcapi-features-2/1.0/conf/crs'):
            self.assertIn(part, conf)

    def test_openapi_is_served(self):
        r, body = self.get_json('/openapi')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(body['openapi'].startswith('3.0'))
        self.assertIn('/collections', body['paths'])

    def test_unprefixed_and_unknown_paths_404(self):
        self.assertEqual(self.client.get('/ogc/').status_code, 404)
        self.assertEqual(self.client.get('/ogc/v1/nope').status_code, 404)

    def test_no_trailing_slash_rule(self):
        self.assertEqual(self.client.get('/ogc/v1/conformance').status_code, 200)

    def test_credentials_are_not_on_disk(self):
        text = (self._tmp_path() / 'pygeoapi-config.yml').read_text(encoding='utf8')
        self.assertIn('${DATABASE_PASSWORD}', text)

    def _tmp_path(self):
        from pathlib import Path
        return Path(self._tmp.name)


class CollectionsTests(OgcApiTestCase):
    def test_collections_match_registry(self):
        r, body = self.get_json('/collections?limit=1000')
        self.assertEqual(r.status_code, 200)
        self.assertEqual({c['id'] for c in body['collections']}, published_ids() | {'catalogue'})

    def test_collection_storage_crs_and_crs_list(self):
        r, body = self.get_json('/collections/administrative-province')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(body['storageCrs'], CRS28992)
        self.assertIn(CRS28992, body['crs'])
        self.assertIn(CRS84, body['crs'])
        self.assertEqual(body['title'], 'Provinces')

    def test_large_tables_do_not_count(self):
        import yaml
        from ogcapi.management.commands.ogc_config import CRS84 as _  # noqa: F401
        cfg = yaml.safe_load((self._tmp_path() / 'pygeoapi-config.yml').read_text(encoding='utf8'))
        for key in naming.LARGE_COLLECTIONS:
            provider = cfg['resources'][naming.collection_id(key)]['providers'][0]
            self.assertIs(provider['count'], False)

    def _tmp_path(self):
        from pathlib import Path
        return Path(self._tmp.name)


class ItemsTests(OgcApiTestCase):
    """Rows must be committed: pygeoapi reads through its own connection."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        poly = Polygon(((100000, 450000), (101000, 450000), (101000, 451000),
                        (100000, 451000), (100000, 450000)), srid=settings.COORDINATE_SYSTEM)
        cls.province = Province.objects.create(
            ProvinceName='OGC Test Province', geom=MultiPolygon(poly, srid=settings.COORDINATE_SYSTEM))

    @classmethod
    def tearDownClass(cls):
        Province.objects.filter(pk=cls.province.pk).delete()
        super().tearDownClass()

    def test_items_default_crs_is_crs84_lonlat(self):
        r, body = self.get_json('/collections/administrative-province/items')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Crs'], f'<{CRS84}>')
        coords = body['features'][0]['geometry']['coordinates'][0][0][0]
        self.assertTrue(3 < coords[0] < 8 and 50 < coords[1] < 54, coords)

    def test_items_in_rd_new(self):
        r, body = self.get_json(f'/collections/administrative-province/items?crs={CRS28992}')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Crs'], f'<{CRS28992}>')
        coords = body['features'][0]['geometry']['coordinates'][0][0][0]
        self.assertEqual([round(c) for c in coords], [100000, 450000])

    def test_bbox_crs_filters_in_rd_new(self):
        hit = f'/collections/administrative-province/items?bbox=99000,449000,102000,452000&bbox-crs={CRS28992}'
        miss = f'/collections/administrative-province/items?bbox=500000,100000,501000,101000&bbox-crs={CRS28992}'
        self.assertEqual(len(self.get_json(hit)[1]['features']), 1)
        self.assertEqual(len(self.get_json(miss)[1]['features']), 0)

    def test_single_item(self):
        r, body = self.get_json(f'/collections/administrative-province/items/{self.province.pk}')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(body['properties']['ProvinceName'], 'OGC Test Province')

    def test_unsupported_crs_is_400(self):
        r, _ = self.get_json('/collections/administrative-province/items?crs=http://www.opengis.net/def/crs/EPSG/0/9999')
        self.assertEqual(r.status_code, 400)


class QueryCountAndDeterminismTests(OgcApiTestCase):
    def test_hot_endpoints_use_no_django_queries(self):
        # pygeoapi reads through its own SQLAlchemy connection; Django must not
        # run per-request queries (no auth/session lookup for open GETs).
        for path in ('/collections', '/collections/administrative-province',
                     '/collections/administrative-province/items'):
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.client.get('/ogc/v1' + path).status_code, 200)
            self.assertEqual(len(queries), 0, [q['sql'] for q in queries])

    def test_generator_is_deterministic(self):
        import tempfile
        from io import StringIO
        from pathlib import Path
        from django.core.management import call_command
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            for d in (a, b):
                call_command('ogc_config', output_dir=d, stdout=StringIO())
            for name in ('pygeoapi-config.yml', 'openapi.json'):
                # the config embeds the (temp) output directory of the catalogue file
                first = (Path(a) / name).read_text(encoding='utf8').replace(a, '<out>')
                second = (Path(b) / name).read_text(encoding='utf8').replace(b, '<out>')
                self.assertEqual(first, second, name)


class NoTransactionsTests(OgcApiTestCase):
    """Features Part 4 stays off: writes must go through save() and the DAG receivers."""

    def test_part_4_is_not_declared(self):
        conf = ' '.join(self.get_json('/conformance')[1]['conformsTo'])
        self.assertNotIn('ogcapi-features-4', conf)

    def test_items_are_read_only(self):
        for cid in ('administrative-province', 'catalogue'):
            r = self.client.options(f'/ogc/v1/collections/{cid}/items')
            allow = r.headers.get('Allow', '')
            for verb in ('POST', 'PUT', 'DELETE'):
                self.assertNotIn(verb, allow, f'{cid}: {allow}')
        r = self.client.post('/ogc/v1/collections/administrative-province/items',
                             data='{"type":"Feature","geometry":null,"properties":{}}',
                             content_type='application/geo+json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('not editable', r.content.decode())
        self.assertEqual(self.client.delete('/ogc/v1/collections/administrative-province/items/1').status_code, 400)


class CachedItemsProviderTests(OgcApiTestCase):
    """ogcapi.provider.CrossTwinProvider: same features as the stock provider, cached per layer version."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        srid = settings.COORDINATE_SYSTEM
        cls.provinces = []
        for i in range(3):
            x = 100000 + i * 5000
            poly = Polygon(((x, 450000), (x + 1000, 450000), (x + 1000, 451000),
                            (x, 451000), (x, 450000)), srid=srid)
            cls.provinces.append(Province.objects.create(
                ProvinceName=f'OGC Cache Test {i}', geom=MultiPolygon(poly, srid=srid)))

    @classmethod
    def tearDownClass(cls):
        Province.objects.filter(pk__in=[p.pk for p in cls.provinces]).delete()
        super().tearDownClass()

    def setUp(self):
        from core.cache import get_cache
        get_cache('geojson').clear()

    def _stock(self, path):
        """The same request answered by pygeoapi's stock PostgreSQL provider."""
        from unittest import mock
        from pygeoapi.provider.sql import PostgreSQLProvider
        from ogcapi.provider import CrossTwinProvider
        with mock.patch.object(CrossTwinProvider, 'query', PostgreSQLProvider.query):
            return self.get_json(path)[1]

    def _same_features(self, path):
        fast = self.get_json(path)[1]
        stock = self._stock(path)
        self.assertEqual(fast['numberReturned'], stock['numberReturned'])
        self.assertEqual(fast.get('numberMatched'), stock.get('numberMatched'))
        for a, b in zip(fast['features'], stock['features']):
            self.assertEqual(a['id'], b['id'])
            self.assertEqual(a['properties'], b['properties'])
            ca = a['geometry']['coordinates'][0][0][0]
            cb = b['geometry']['coordinates'][0][0][0]
            self.assertEqual([round(c, 5) for c in ca], [round(c, 5) for c in cb])
        return fast

    def test_same_features_as_stock_provider(self):
        base = '/collections/administrative-province/items'
        body = self._same_features(base + '?limit=1000')
        self.assertGreaterEqual(body['numberReturned'], 3)
        self._same_features(base + '?limit=2&offset=1')
        self._same_features(f'{base}?crs={CRS28992}&limit=1000')
        self._same_features(base + '?bbox=99000,449000,106000,452000&bbox-crs=' + CRS28992)

    def test_second_request_is_served_from_the_cache(self):
        from unittest import mock
        from ogcapi.provider import CrossTwinProvider
        path = '/ogc/v1/collections/administrative-province/items?limit=1000'
        self.assertEqual(self.client.get(path).status_code, 200)
        with mock.patch.object(CrossTwinProvider, '_sql', side_effect=AssertionError('cache miss')):
            self.assertEqual(self.client.get(path).status_code, 200)

    def test_bumping_the_layer_version_invalidates(self):
        from core.cache import bump_layer_version
        path = '/collections/administrative-province/items?limit=1000'
        before = self.get_json(path)[1]['numberReturned']
        Province.objects.filter(pk=self.provinces[0].pk).update(ProvinceName='renamed')
        stale = self.get_json(path)[1]
        self.assertEqual(stale['numberReturned'], before)
        names = {f['properties']['ProvinceName'] for f in stale['features']}
        self.assertNotIn('renamed', names)          # update() bypasses signals: still cached
        bump_layer_version(Province)
        names = {f['properties']['ProvinceName'] for f in self.get_json(path)[1]['features']}
        self.assertIn('renamed', names)

    def test_other_queries_use_the_stock_provider(self):
        from unittest import mock
        from ogcapi.provider import CrossTwinProvider
        with mock.patch.object(CrossTwinProvider, '_fast_page', side_effect=AssertionError('fast path')):
            for q in ('?sortby=-id', '?properties=ProvinceName', '?skipGeometry=true',
                      '?resulttype=hits',
                      '?crs=http://www.opengis.net/def/crs/EPSG/0/4326'):
                r = self.client.get('/ogc/v1/collections/administrative-province/items' + q)
                self.assertEqual(r.status_code, 200, q)
