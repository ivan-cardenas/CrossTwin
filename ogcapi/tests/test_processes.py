"""Read-only what-if processes: descriptions, parity with the dashboards, validation, no writes."""
from django.test import tag
import json

import jsonschema
from django.db import connection
from django.test.utils import CaptureQueriesContext

from builtup import views as builtup_views
from housing import views as housing_views
from mainMap import views as map_views
from ogcapi.processes import PROCESSORS, WRITE_PROCESS_IDS
from ogcapi.processes.base import to_plain_json
from ogcapi.tests.base import OgcApiDbTestCase
from urban_heat import views as heat_views
from watersupply import views as water_views
from watersupply.tests.factories import make_city

EXECUTE = '/ogc/v1/processes/{}/execution'


class ProcessCase(OgcApiDbTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.city = make_city(cityName='Processville')

    def run_process(self, pid, **inputs):
        return self.client.post(EXECUTE.format(pid), data=json.dumps({'inputs': inputs}),
                                content_type='application/json')

    def result(self, pid, **inputs):
        r = self.run_process(pid, **inputs)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()


class DescriptionTests(ProcessCase):
    def test_every_registered_process_is_listed(self):
        r = self.client.get('/ogc/v1/processes')
        self.assertEqual(r.status_code, 200)
        self.assertEqual({p['id'] for p in r.json()['processes']}, set(PROCESSORS))

    def test_descriptions_are_complete_and_schemas_valid(self):
        for pid in PROCESSORS:
            body = self.client.get(f'/ogc/v1/processes/{pid}').json()
            self.assertEqual(body['id'], pid)
            for key in ('version', 'title', 'description', 'jobControlOptions', 'inputs', 'outputs', 'example', 'links'):
                self.assertIn(key, body, f'{pid}: {key}')
            if pid in WRITE_PROCESS_IDS:
                self.assertEqual(body['jobControlOptions'], ['async-execute'], pid)
            else:   # pygeoapi adds async-execute to every process when the manager is async; what-ifs still answer at once
                self.assertEqual(body['jobControlOptions'][0], 'sync-execute', pid)
            for name, spec in body['inputs'].items():
                jsonschema.Draft202012Validator.check_schema(spec['schema'])
                self.assertIn('minOccurs', spec, f'{pid}.{name}')
            for spec in body['outputs'].values():
                jsonschema.Draft202012Validator.check_schema(spec['schema'])

    def test_examples_are_valid_inputs(self):
        for pid in PROCESSORS:
            body = self.client.get(f'/ogc/v1/processes/{pid}').json()
            for name, value in body['example']['inputs'].items():
                jsonschema.validate(value, body['inputs'][name]['schema'])
            required = {n for n, s in body['inputs'].items() if s['minOccurs'] >= 1}
            self.assertLessEqual(required, set(body['example']['inputs']), pid)

    def test_write_processes_are_the_async_ones(self):
        self.assertEqual({pid for pid in PROCESSORS if pid in WRITE_PROCESS_IDS}, set(WRITE_PROCESS_IDS))
        self.assertEqual(len(PROCESSORS) - len(WRITE_PROCESS_IDS), 6)    # the read-only what-ifs

    def test_process_records_are_in_the_catalogue(self):
        for pid in PROCESSORS:
            r = self.client.get(f'/ogc/v1/collections/catalogue/items/process-{pid}')
            self.assertEqual(r.status_code, 200, pid)
            props = r.json()['properties']
            self.assertEqual(props['type'], 'process')
            self.assertEqual(props['dct:hasVersion'], '1.0.0')
            self.assertIn('crosstwin:dagEdges', props)


class ParityTests(ProcessCase):
    """A process returns exactly what the dashboard's _build_indicators gives for the same inputs."""

    def test_watersupply(self):
        out = self.result('watersupply-indicators', level='city', location='Processville', year=2026,
                          consumption=140, rain_mm=30, climate='2050_Hd', pop_scenario='prognose', pop_growth=1.5)
        data = water_views._get_adminUnit_data('city', 'Processville', 2026, 'prognose', 1.5, water_views.DEFAULT_SEASON)
        expected = water_views._build_indicators(data, consumption_override=140.0, rain_mm=30.0, climate_key='2050_Hd')
        self.assertEqual(out['indicators'], to_plain_json(expected))

    def test_housing(self):
        out = self.result('housing-indicators', level='city', location='Processville', year=2026,
                          household_size=2.4, mortgage_rate=5.5)
        data = housing_views._get_adminUnit_data('city', 'Processville', 2026, *self.default_population())
        expected = housing_views._build_indicators(data, household_size_override=2.4, mortgage_rate_override=5.5, year=2026)
        self.assertEqual(out['indicators'], to_plain_json(expected))

    def test_housing_matches_the_json_endpoint(self):
        from django.urls import reverse
        out = self.result('housing-indicators', level='city', location='Processville', year=2026)
        r = self.client.get(reverse('housing:housing_indicators_json', args=['city', 'Processville', 2026]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(out['indicators'], r.json()['indicators'])

    def test_urban_heat_heat_mode_changes_the_result(self):
        average = self.result('urban-heat-indicators', level='city', location='Processville', climate='2050_Hd')
        warmest = self.result('urban-heat-indicators', level='city', location='Processville', climate='2050_Hd',
                              climate_heat='warmest')
        self.assertNotEqual(average['indicators'], warmest['indicators'])
        data = heat_views._get_adminUnit_data('city', 'Processville')
        self.assertEqual(warmest['indicators'], to_plain_json(heat_views._build_indicators(data, {}, '2050_Hd', 'warmest')))

    def test_urban_heat_vegetation_is_clamped_and_finite(self):
        self.assertEqual(heat_views.compute_indicators('city', 'Processville', {'vegetation_pct': '250'})[1]['vegetation_pct'], 100.0)
        base = heat_views.compute_indicators('city', 'Processville', {})[1]['vegetation_pct']
        for bad in ('nan', 'inf', 'x', ''):
            self.assertEqual(heat_views.compute_indicators('city', 'Processville', {'vegetation_pct': bad})[1]['vegetation_pct'], base)

    def test_urban_heat(self):
        out = self.result('urban-heat-indicators', level='city', location='Processville', ta_c=36, climate='2050_Hd')
        data = heat_views._get_adminUnit_data('city', 'Processville')
        expected = heat_views._build_indicators(data, {'ta_c': 36.0}, '2050_Hd', 'average')
        self.assertEqual(out['indicators'], to_plain_json(expected))

    def test_builtup(self):
        out = self.result('builtup-indicators', level='city', location='Processville', year=2026, green_added_ha=4)
        data = builtup_views._get_adminUnit_data('city', 'Processville', 2026, *self.default_population())
        expected = builtup_views._build_indicators(data, green_added_ha=4.0)
        self.assertEqual(out['indicators'], to_plain_json(expected))

    def test_climate_effects(self):
        out = self.result('climate-effects', climate='2050_Hd', level='city', location='Processville')
        expected = map_views.compute_climate_effects({'climate': '2050_Hd', 'level': 'city', 'location': 'Processville'})
        expected.pop('using_mock')
        self.assertEqual(out['effects'], to_plain_json(expected))

    def default_population(self):
        from administrative.calculations.population import DEFAULT_SCENARIO
        return DEFAULT_SCENARIO, 0.0

    def test_dashboard_view_and_process_agree(self):
        from django.urls import reverse
        out = self.result('builtup-indicators', level='city', location='Processville', year=2026)
        r = self.client.get(reverse('builtup:builtup_indicators_json', args=['city', 'Processville', 2026]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(out['indicators'], r.json()['indicators'])


@tag("slow")
class NeighbourhoodTests(ProcessCase):
    # about 100 m x 110 m: generating a neighbourhood is slow, keep the site small
    OUTLINE = {'type': 'Polygon', 'coordinates': [[[6.85, 52.21], [6.8515, 52.21], [6.8515, 52.211],
                                                    [6.85, 52.211], [6.85, 52.21]]]}

    def test_preview_matches_the_helper(self):
        from builtup.views_generator import compute_preview
        out = self.result('neighbourhood-preview', outline=self.OUTLINE)
        self.assertEqual(out['preview'], to_plain_json(compute_preview({'outline': self.OUTLINE})))
        self.assertEqual(out['preview']['layout']['type'], 'FeatureCollection')

    def test_bad_outline_is_400(self):
        r = self.run_process('neighbourhood-preview', outline={'type': 'Point', 'coordinates': [6, 52]})
        self.assertEqual(r.status_code, 400)


class ValidationTests(ProcessCase):
    def test_unknown_unit_is_400_not_demo_data(self):
        r = self.run_process('housing-indicators', level='city', location='Nowhere', year=2026)
        self.assertEqual(r.status_code, 400)
        self.assertIn('Administrative unit not found', r.content.decode())

    def test_missing_required_input(self):
        r = self.run_process('housing-indicators', level='city', year=2026)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Missing required input 'location'", r.content.decode())

    def test_unknown_input_is_rejected(self):
        r = self.run_process('builtup-indicators', location='Processville', year=2026, bogus=1)
        self.assertEqual(r.status_code, 400)
        self.assertIn('Unknown input', r.content.decode())

    def test_out_of_range_and_bad_type_are_rejected(self):
        for inputs in ({'household_size': 99}, {'mortgage_rate': 'high'}, {'level': 'galaxy'}):
            r = self.run_process('housing-indicators', location='Processville', year=2026, **inputs)
            self.assertEqual(r.status_code, 400, inputs)
            self.assertIn('Invalid input', r.content.decode())

    def test_unknown_process_is_404(self):
        self.assertEqual(self.client.post(EXECUTE.format('nope'), data='{}', content_type='application/json').status_code, 404)

    def test_results_carry_their_provenance(self):
        out = self.result('urban-heat-indicators', level='city', location='Processville')
        self.assertEqual(out['provenance']['process'], 'urban-heat-indicators')
        self.assertEqual(out['provenance']['version'], '1.0.0')
        self.assertIn('crosstwin_commit', out['provenance'])
        self.assertIn('uncommitted_changes', out['provenance'])
        self.assertEqual(out['provenance']['inputs'], {'level': 'city', 'location': 'Processville'})


@tag("slow")
class ReadOnlyTests(ProcessCase):
    def test_no_process_writes(self):
        calls = {
            'watersupply-indicators': dict(level='city', location='Processville', year=2026),
            'housing-indicators': dict(level='city', location='Processville', year=2026),
            'urban-heat-indicators': dict(level='city', location='Processville'),
            'builtup-indicators': dict(level='city', location='Processville', year=2026),
            'climate-effects': dict(climate='2050_Hd', level='city', location='Processville'),
            'neighbourhood-preview': dict(outline=NeighbourhoodTests.OUTLINE),
        }
        self.assertEqual(set(calls), set(PROCESSORS) - WRITE_PROCESS_IDS)
        for pid, inputs in calls.items():
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.run_process(pid, **inputs).status_code, 200, pid)
            writes = [q['sql'][:80] for q in queries if q['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE'))]
            self.assertEqual(writes, [], pid)
