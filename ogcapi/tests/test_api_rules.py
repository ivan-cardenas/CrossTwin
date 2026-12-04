"""NL API Strategie rules at /ogc/v1: CORS, API-Version, conditional GET, Accept-Crs, OpenAPI hygiene."""
import json

from django.conf import settings
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.test import SimpleTestCase, override_settings

from administrative.models import Province
from ogcapi import openapi_fix
from ogcapi.config import API_VERSION
from ogcapi.processes import WRITE_PROCESS_IDS
from ogcapi.tests.base import OgcApiTestCase
from ogcapi.urls import accept_crs_uri

ITEMS = '/ogc/v1/collections/administrative-province/items'
CRS4258 = 'http://www.opengis.net/def/crs/EPSG/0/4258'
CRS84 = 'http://www.opengis.net/def/crs/OGC/1.3/CRS84'


class AcceptCrsParsingTests(SimpleTestCase):
    def test_epsg_code_and_uri_forms(self):
        self.assertEqual(accept_crs_uri('EPSG:4258'), CRS4258)
        self.assertEqual(accept_crs_uri('epsg:4258'), CRS4258)
        self.assertEqual(accept_crs_uri(f'<{CRS4258}>'), CRS4258)
        self.assertEqual(accept_crs_uri('CRS84'), CRS84)

    def test_first_allowed_of_a_list_wins(self):
        self.assertEqual(accept_crs_uri('EPSG:9999, EPSG:28992;q=0.5'),
                         'http://www.opengis.net/def/crs/EPSG/0/28992')

    def test_unknown_crs_is_none(self):
        self.assertIsNone(accept_crs_uri('EPSG:9999'))
        self.assertIsNone(accept_crs_uri(''))


class OpenApiFixTests(SimpleTestCase):
    def doc(self):
        return {
            'info': {'version': '1.0.0'},
            'paths': {
                '/processes/sky-view-factor/execution': {'post': {'responses': {'201': {'description': 'ok'}}}},
                '/processes/housing-indicators/execution': {'post': {'responses': {'200': {'description': 'ok'}}}},
                '/jobs': {'get': {'responses': {'200': {'$ref': 'https://x/y.yaml#/a'}}}},
                '/jobs/{jobId}': {'get': {'responses': {}}, 'delete': {'responses': {}}},
            },
            'components': {'x': [{'$ref': 'https://schemas.opengis.net\\ogcapi/features/a.yaml#/b'},
                                 {'$ref': '#/components/local\\kept'}]},
        }

    def test_backslash_in_url_refs_is_fixed(self):
        oas = openapi_fix.apply(self.doc(), {'sky-view-factor'})
        self.assertEqual(oas['components']['x'][0]['$ref'], 'https://schemas.opengis.net/ogcapi/features/a.yaml#/b')
        self.assertEqual(oas['components']['x'][1]['$ref'], '#/components/local\\kept')  # not a URL: untouched

    def test_write_process_and_jobs_declare_security(self):
        paths = openapi_fix.apply(self.doc(), {'sky-view-factor'})['paths']
        post = paths['/processes/sky-view-factor/execution']['post']
        self.assertEqual(post['security'], [{'sessionCookie': [], 'csrfToken': []}, {'bearerAuth': []}])
        self.assertNotIn('security', paths['/processes/housing-indicators/execution']['post'])
        self.assertEqual(paths['/jobs']['get']['security'], [{'sessionCookie': []}, {'bearerAuth': []}])
        self.assertEqual(paths['/jobs/{jobId}']['delete']['security'],
                         [{'sessionCookie': [], 'csrfToken': []}, {'bearerAuth': []}])

    def test_version_header_and_tile_matrix_sets(self):
        oas = openapi_fix.apply(self.doc(), set())
        self.assertIn('API-Version', oas['components']['headers'])
        inline = oas['paths']['/processes/sky-view-factor/execution']['post']['responses']['201']
        self.assertIn('API-Version', inline['headers'])
        self.assertNotIn('headers', oas['paths']['/jobs']['get']['responses']['200'])   # a $ref: left alone
        self.assertIn('/TileMatrixSets', oas['paths'])

    def test_is_idempotent(self):
        once = json.dumps(openapi_fix.apply(self.doc(), {'sky-view-factor'}), sort_keys=True)
        again = json.dumps(openapi_fix.apply(json.loads(once), {'sky-view-factor'}), sort_keys=True)
        self.assertEqual(once, again)


class GeneratedOpenApiTests(OgcApiTestCase):
    def test_served_document_has_no_broken_refs_and_declares_security(self):
        r, body = self.get_json('/openapi?f=json')
        self.assertEqual(r.status_code, 200)
        refs =[part.split('"')[0] for part in json.dumps(body).split('"$ref": "')[1:]]
        self.assertTrue(refs)
        self.assertEqual([ref for ref in refs if ref.startswith('http') and '\\' in ref], [])
        self.assertIn('sessionCookie', body['components']['securitySchemes'])
        self.assertEqual(body['components']['securitySchemes']['bearerAuth']['scheme'], 'bearer')
        for pid in WRITE_PROCESS_IDS:
            self.assertIn('security', body['paths'][f'/processes/{pid}/execution']['post'], pid)
        self.assertIn('/TileMatrixSets', body['paths'])


class ApiRulesHeadersTests(OgcApiTestCase):
    def test_api_version_on_errors(self):
        for response in (self.client.get('/ogc/v1/nope'),
                         self.client.post('/ogc/v1/processes/sky-view-factor/execution',
                                          data='{}', content_type='application/json'),
                         self.client.get('/ogc/v1/jobs')):
            self.assertIn(response.status_code, (401, 404))
            self.assertEqual(response['API-Version'], API_VERSION)
            self.assertIn('code', response.json())

    def test_unknown_path_is_an_ogc_exception_not_html(self):
        response = self.client.get('/ogc/v1/nope')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()['code'], 'NotFound')

    def test_cors_header_only_with_origin(self):
        self.assertNotIn('Access-Control-Allow-Origin', self.client.get('/ogc/v1/conformance'))
        response = self.client.get('/ogc/v1/conformance', HTTP_ORIGIN='https://app.example.org')
        self.assertEqual(response['Access-Control-Allow-Origin'], '*')
        self.assertNotIn('Access-Control-Allow-Credentials', response)
        self.assertIn('API-Version', response['Access-Control-Expose-Headers'])

    @override_settings(OGC_API={**settings.OGC_API, 'CORS_ORIGINS': ['https://good.example.org']})
    def test_cors_whitelist(self):
        good = self.client.get('/ogc/v1/conformance', HTTP_ORIGIN='https://good.example.org')
        self.assertEqual(good['Access-Control-Allow-Origin'], 'https://good.example.org')
        self.assertIn('Origin', good['Vary'])
        bad = self.client.get('/ogc/v1/conformance', HTTP_ORIGIN='https://evil.example.org')
        self.assertNotIn('Access-Control-Allow-Origin', bad)

    @override_settings(OGC_API={**settings.OGC_API, 'CORS': False})
    def test_cors_can_be_switched_off(self):
        response = self.client.get('/ogc/v1/conformance', HTTP_ORIGIN='https://app.example.org')
        self.assertNotIn('Access-Control-Allow-Origin', response)

    def test_preflight(self):
        response = self.client.options('/ogc/v1/processes/housing-indicators/execution',
                                       HTTP_ORIGIN='https://app.example.org',
                                       HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST')
        self.assertEqual(response.status_code, 204)
        self.assertIn('POST', response['Access-Control-Allow-Methods'])
        self.assertIn('Prefer', response['Access-Control-Allow-Headers'])
        self.assertEqual(response['API-Version'], API_VERSION)

    def test_conditional_get(self):
        first = self.client.get('/ogc/v1/conformance')
        etag = first['ETag']
        self.assertTrue(etag.startswith('W/"'))
        self.assertEqual(first['Cache-Control'], 'no-cache')
        self.assertIn('Accept', first['Vary'])
        second = self.client.get('/ogc/v1/conformance', HTTP_IF_NONE_MATCH=etag,
                                 HTTP_ORIGIN='https://app.example.org')
        self.assertEqual(second.status_code, 304)
        self.assertEqual(second.content, b'')
        self.assertEqual(second['ETag'], etag)
        self.assertEqual(second['API-Version'], API_VERSION)
        self.assertEqual(second['Access-Control-Allow-Origin'], '*')
        other = self.client.get('/ogc/v1/conformance', HTTP_IF_NONE_MATCH='W/"other"')
        self.assertEqual(other.status_code, 200)

    def test_posts_are_never_tagged(self):
        response = self.client.post('/ogc/v1/processes/sky-view-factor/execution', data='{}',
                                    content_type='application/json')
        self.assertNotIn('ETag', response)


class AcceptCrsTests(OgcApiTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        poly = Polygon(((100000, 450000), (101000, 450000), (101000, 451000),
                        (100000, 451000), (100000, 450000)), srid=settings.COORDINATE_SYSTEM)
        cls.province = Province.objects.create(
            ProvinceName='OGC Accept-Crs Province', geom=MultiPolygon(poly, srid=settings.COORDINATE_SYSTEM))

    @classmethod
    def tearDownClass(cls):
        Province.objects.filter(pk=cls.province.pk).delete()
        super().tearDownClass()

    def test_etrs89_is_offered_by_every_collection(self):
        r, body = self.get_json('/collections/administrative-province')
        self.assertIn(CRS4258, body['crs'])

    def test_accept_crs_selects_the_response_crs(self):
        response = self.client.get(ITEMS, HTTP_ACCEPT_CRS='EPSG:28992')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Crs'], '<http://www.opengis.net/def/crs/EPSG/0/28992>')
        coords = response.json()['features'][0]['geometry']['coordinates'][0][0][0]
        self.assertEqual([round(c) for c in coords], [100000, 450000])

    def test_etrs89_response(self):
        response = self.client.get(ITEMS, HTTP_ACCEPT_CRS='EPSG:4258')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Crs'], f'<{CRS4258}>')
        a, b = response.json()['features'][0]['geometry']['coordinates'][0][0][0]
        self.assertTrue((3 < a < 8 and 50 < b < 54) or (50 < a < 54 and 3 < b < 8), (a, b))

    def test_crs_parameter_wins_over_the_header(self):
        response = self.client.get(ITEMS, {'crs': CRS84}, HTTP_ACCEPT_CRS='EPSG:28992')
        self.assertEqual(response['Content-Crs'], f'<{CRS84}>')

    def test_not_available_crs_is_406(self):
        response = self.client.get(ITEMS, HTTP_ACCEPT_CRS='EPSG:9999')
        self.assertEqual(response.status_code, 406)
        self.assertEqual(response.json()['code'], 'NotAcceptable')
        self.assertEqual(response['API-Version'], API_VERSION)

    def test_missing_header_keeps_crs84_default(self):
        response = self.client.get(ITEMS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Crs'], f'<{CRS84}>')
