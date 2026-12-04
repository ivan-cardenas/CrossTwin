"""RFC 9457 problem details on the map / app JSON endpoints (core/http.py)."""
import json

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.http import PROBLEM_JSON, problem


class ProblemHelperTests(SimpleTestCase):
    def test_members_and_content_type(self):
        response = problem(404, 'Nothing here', using_mock=True)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response['Content-Type'], PROBLEM_JSON)
        self.assertEqual(json.loads(response.content), {
            'type': 'about:blank', 'title': 'Not Found', 'status': 404,
            'detail': 'Nothing here', 'error': 'Nothing here', 'using_mock': True})

    def test_title_override_and_odd_status(self):
        body = json.loads(problem(499, 'x', title='Custom').content)
        self.assertEqual(body['title'], 'Custom')
        self.assertEqual(json.loads(problem(499, 'x').content)['title'], 'Error')

    def test_exception_detail_is_a_string(self):
        self.assertEqual(json.loads(problem(400, ValueError('bad bbox')).content)['detail'], 'bad bbox')


class EndpointProblemTests(TestCase):
    def assertProblem(self, response, status):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response['Content-Type'], PROBLEM_JSON)
        body = response.json()
        self.assertEqual(body['status'], status)
        self.assertEqual(body['error'], body['detail'])   # legacy alias read by older callers
        return body

    def test_missing_query_params_is_problem_400(self):
        self.assertProblem(self.client.get('/map/admin-unit/'), 400)

    def test_unknown_raster_is_problem_404(self):
        self.assertProblem(self.client.get('/map/raster/nope/Nothing/info/'), 404)

    def test_importer_denies_with_problem_401(self):
        self.assertProblem(self.client.post(reverse('importer:start_external_import')), 401)

    def test_unknown_unit_json_is_404_with_the_demo_data_as_extras(self):
        for name in ('builtup:builtup_indicators_json', 'housing:housing_indicators_json'):
            body = self.assertProblem(self.client.get(reverse(name, args=['city', 'Nowhere', 2026])), 404)
            self.assertTrue(body['using_mock'], name)
            self.assertIn('indicators', body)

    def test_climate_run_validation_is_problem_400(self):
        from django.contrib.auth import get_user_model
        self.client.force_login(get_user_model().objects.create_user('p3-staff', password='x', is_staff=True))
        response = self.client.post('/map/climate/runs/', {'climate': 'current'})
        body = self.assertProblem(response, 400)
        self.assertIn('future scenario', body['detail'])
