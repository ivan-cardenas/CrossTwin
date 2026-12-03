from core.data_sources import REFERENCES
from core.utils import RASTER_REGISTRY
from ogcapi import catalogue, naming
from ogcapi.tests.base import OgcApiTestCase
from ogcapi.tests.test_features import published_ids


class CatalogueTests(OgcApiTestCase):
    def records(self, query=''):
        r, body = self.get_json('/collections/catalogue/items?limit=1000' + query)
        self.assertEqual(r.status_code, 200)
        return body['features']

    def test_catalogue_is_a_record_collection(self):
        r, body = self.get_json('/collections/catalogue')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(body['itemType'], 'record')
        conf = ' '.join(self.get_json('/conformance')[1]['conformsTo'])
        self.assertIn('ogcapi-records-1/1.0/conf/core', conf)

    def test_every_feature_collection_has_a_record(self):
        ids = {f['id'] for f in self.records()}
        self.assertLessEqual(published_ids(), ids)

    def test_every_raster_layer_and_reference_has_a_record(self):
        ids = {f['id'] for f in self.records()}
        self.assertLessEqual({naming.collection_id(k) for k in RASTER_REGISTRY}, ids)
        self.assertEqual(len([i for i in ids if i.startswith('source-')]),
                         len({catalogue.slug(k) for k, _, _ in REFERENCES}))

    def test_ids_are_unique(self):
        ids = [f['id'] for f in self.records()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_dataset_record_carries_dcat_ap_nl(self):
        r, rec = self.get_json('/collections/catalogue/items/administrative-province')
        self.assertEqual(r.status_code, 200)
        self.assertIn(catalogue.DCAT_AP_NL, rec['conformsTo'])
        self.assertIn(catalogue.RECORD_CORE, rec['conformsTo'])
        p = rec['properties']
        for term in ('dct:title', 'dct:description', 'dct:license', 'dct:publisher',
                     'dct:conformsTo', 'dcat:distribution', 'prov:wasDerivedFrom'):
            self.assertIn(term, p, term)
        self.assertEqual(p['type'], 'dataset')
        self.assertTrue(p['prov:wasDerivedFrom'], 'Province is filled by a PDOK importer entry')
        access = p['dcat:distribution'][0]['dcat:accessURL']
        self.assertTrue(access.endswith('/v1/collections/administrative-province/items'), access)

    def test_reference_record_cites_where_it_is_used(self):
        r, body = self.get_json('/collections/catalogue/items?limit=1000&type=reference')
        self.assertEqual(r.status_code, 200)
        rec = next(f for f in body['features'] if f['id'] == 'source-walk-score-methodology')
        self.assertIn('builtup/calculations/chain.py', rec['properties']['dct:isReferencedBy'])

    def test_free_text_search(self):
        found = {f['id'] for f in self.records('&q=Walk Score')}
        self.assertIn('source-walk-score-methodology', found)

    def test_unknown_record_is_404(self):
        self.assertEqual(self.client.get('/ogc/v1/collections/catalogue/items/nope').status_code, 404)


class CataloguePureTests(OgcApiTestCase):
    """build_records is pure: same inputs, same records, sorted by id."""

    def test_slug(self):
        self.assertEqual(catalogue.slug("KNMI'23"), 'knmi-23')

    def test_bbox_polygon(self):
        poly = catalogue.bbox_polygon([3, 50, 7, 54])
        self.assertEqual(poly['coordinates'][0][0], poly['coordinates'][0][-1])
        self.assertIsNone(catalogue.bbox_polygon(None))

    def test_catalogue_file_is_reproducible(self):
        import tempfile
        from io import StringIO
        from pathlib import Path
        from django.core.management import call_command
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            for d in (a, b):
                call_command('ogc_config', output_dir=d, stdout=StringIO(), no_openapi=True)
            self.assertEqual((Path(a) / 'catalogue.tinydb').read_bytes(),
                             (Path(b) / 'catalogue.tinydb').read_bytes())
