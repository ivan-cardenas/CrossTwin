"""Phase 5: OGC API - Tiles (vector tiles cut on the fly by PostGIS)."""
import math

from django.conf import settings
from django.contrib.gis.geos import MultiPolygon, Point, Polygon

from administrative.models import Province
from ogcapi.tests.base import OgcApiTestCase

Z = 8


def tile_of(x_rd, y_rd, z=Z):
    """XYZ tile (WebMercatorQuad) that contains an RD New point."""
    lon, lat = Point(x_rd, y_rd, srid=settings.COORDINATE_SYSTEM).transform(4326, clone=True).coords
    n = 2 ** z
    col = int((lon + 180) / 360 * n)
    row = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return row, col


class TileTests(OgcApiTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        poly = Polygon(((100000, 450000), (101000, 450000), (101000, 451000),
                        (100000, 451000), (100000, 450000)), srid=settings.COORDINATE_SYSTEM)
        cls.province = Province.objects.create(
            ProvinceName='OGC Tile Province', geom=MultiPolygon(poly, srid=settings.COORDINATE_SYSTEM))

    @classmethod
    def tearDownClass(cls):
        Province.objects.filter(pk=cls.province.pk).delete()
        super().tearDownClass()

    def test_collection_advertises_tiles(self):
        body = self.get_json('/collections/administrative-province')[1]
        self.assertIn('tiles', {link['rel'].rsplit('/', 1)[-1] for link in body['links']} | {link.get('rel') for link in body['links']}
                      | {'tiles' for link in body['links'] if 'tiles' in link['href']})

    def test_tilesets_are_listed(self):
        r, body = self.get_json('/collections/administrative-province/tiles?f=json')
        self.assertEqual(r.status_code, 200)
        ids = {t.get('tileMatrixSetURI', '').rsplit('/', 1)[-1] or t.get('title') for t in body['tilesets']}
        self.assertIn('WebMercatorQuad', ids)

    def test_tile_matrix_set_list_and_single(self):
        r, body = self.get_json('/TileMatrixSets?f=json')
        self.assertEqual(r.status_code, 200)
        self.assertIn('WebMercatorQuad', {s['id'] for s in body['tileMatrixSets']})
        for fmt in ('json', 'html'):
            r = self.client.get(f'/ogc/v1/TileMatrixSets/WebMercatorQuad?f={fmt}')
            self.assertEqual(r.status_code, 200, fmt)
        self.assertEqual(self.get_json('/TileMatrixSets/WebMercatorQuad?f=json')[1]['id'], 'WebMercatorQuad')

    def test_tiles_conformance_is_declared(self):
        conf = ' '.join(self.get_json('/conformance')[1]['conformsTo'])
        self.assertIn('ogcapi-tiles-1/1.0/conf/core', conf)

    def test_tile_with_the_province_is_a_vector_tile(self):
        row, col = tile_of(100500, 450500)
        r = self.client.get(f'/ogc/v1/collections/administrative-province/tiles/WebMercatorQuad/{Z}/{row}/{col}?f=mvt')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/vnd.mapbox-vector-tile')
        self.assertGreater(len(r.content), 20)
        self.assertIn(b'OGC Tile Province', r.content)

    def test_tile_without_features_is_empty(self):
        row, col = tile_of(100500, 450500)
        r = self.client.get(f'/ogc/v1/collections/administrative-province/tiles/WebMercatorQuad/{Z}/{row}/{col + 3}?f=mvt')
        self.assertIn(r.status_code, (200, 204, 404))
        if r.status_code == 200:
            self.assertNotIn(b'OGC Tile Province', r.content)

    def test_tiles_are_read_only(self):
        r = self.client.post('/ogc/v1/collections/administrative-province/tiles/WebMercatorQuad/0/0/0')
        self.assertIn(r.status_code, (400, 404, 405))
