"""Phase 4: staff-only async write processes and the job manager."""
import json
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client

from ogcapi.processes import PROCESSORS, WRITE_PROCESS_IDS
from ogcapi.tests.base import OgcApiTestCase

EXECUTE = '/ogc/v1/processes/{}/execution'
SUMMARY = {'id': 7, 'repriced': 3}


class JobTests(OgcApiTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        User = get_user_model()
        cls.staff = User.objects.create_user('ogc-staff', password='x', is_staff=True)
        cls.plain = User.objects.create_user('ogc-plain', password='x')

    @classmethod
    def tearDownClass(cls):
        with connection.cursor() as cur:
            cur.execute("DELETE FROM jobs WHERE process_id = 'price-model-reprice'")
        cls.staff.delete()
        cls.plain.delete()
        super().tearDownClass()

    def staff_client(self, **kw):
        client = Client(**kw)
        client.force_login(self.staff)
        return client

    def submit(self, client, pid='price-model-reprice', inputs=None):
        return client.post(EXECUTE.format(pid), data=json.dumps({'inputs': inputs or {}}),
                           content_type='application/json', HTTP_PREFER='respond-async')

    def wait(self, client, location):
        for _ in range(100):
            job = client.get(location).json()
            if job['status'] in ('successful', 'failed'):
                return job
            time.sleep(0.1)
        self.fail('job did not finish')

    def test_write_processes_are_all_registered_and_async(self):
        self.assertEqual(len(WRITE_PROCESS_IDS), 8)
        self.assertLessEqual(WRITE_PROCESS_IDS, set(PROCESSORS))
        for pid in WRITE_PROCESS_IDS:
            body = self.get_json(f'/processes/{pid}')[1]
            self.assertEqual(body['jobControlOptions'], ['async-execute'], pid)

    def test_anonymous_cannot_run_a_write_process(self):
        response = self.submit(self.client)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()['code'], 'Unauthorized')

    def test_non_staff_is_forbidden(self):
        client = Client()
        client.force_login(self.plain)
        self.assertEqual(self.submit(client).status_code, 403)

    def test_csrf_is_enforced_for_staff(self):
        client = self.staff_client(enforce_csrf_checks=True)
        self.assertEqual(self.submit(client).status_code, 403)

    def test_anonymous_cannot_delete_a_job(self):
        self.assertEqual(self.client.delete('/ogc/v1/jobs/abc').status_code, 401)

    def test_job_list_and_status_are_staff_only(self):
        # A job row stores its inputs and the submitting user.
        for path in ('/ogc/v1/jobs', '/ogc/v1/jobs/abc', '/ogc/v1/jobs/abc/results'):
            self.assertEqual(self.client.get(path).status_code, 401, path)
        client = Client()
        client.force_login(self.plain)
        self.assertEqual(client.get('/ogc/v1/jobs').status_code, 403)
        self.assertEqual(self.staff_client().get('/ogc/v1/jobs').status_code, 200)

    def test_what_if_stays_open_and_leaves_no_job(self):
        with connection.cursor() as cur:
            cur.execute('SELECT count(*) FROM jobs')
            before = cur.fetchone()[0]
        response = self.client.post(EXECUTE.format('water-supply-indicators'), data=json.dumps({'inputs': {}}),
                                    content_type='application/json')
        self.assertNotEqual(response.status_code, 401)
        self.assertFalse(response.headers.get('Location'))
        with connection.cursor() as cur:
            cur.execute('SELECT count(*) FROM jobs')
            self.assertEqual(cur.fetchone()[0], before)

    def test_staff_job_runs_and_records_provenance(self):
        client = self.staff_client()
        with mock.patch('housing.views.price_model_reprice_summary', return_value=SUMMARY):
            response = self.submit(client)
            self.assertEqual(response.status_code, 201)
            location = response.headers['Location']
            job = self.wait(client, location)
        self.assertEqual(job['status'], 'successful')
        self.assertEqual(job['processID'], 'price-model-reprice')
        result = client.get(location + '/results?f=json')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['result'], SUMMARY)
        with connection.cursor() as cur:
            cur.execute('SELECT process_version, inputs, requested_by_id FROM jobs WHERE identifier = %s',
                        [location.rstrip('/').rsplit('/', 1)[1]])
            version, inputs, user_id = cur.fetchone()
        self.assertEqual(version, '1.0.0')
        self.assertEqual(json.loads(inputs) if isinstance(inputs, str) else inputs, {})
        self.assertEqual(user_id, self.staff.pk)

    def test_failed_job_is_reported(self):
        client = self.staff_client()
        with mock.patch('housing.views.price_model_reprice_summary', side_effect=ValueError('No price model is fitted yet.')):
            location = self.submit(client).headers['Location']
            job = self.wait(client, location)
        self.assertEqual(job['status'], 'failed')

    def test_delete_job_is_staff_only(self):
        client = self.staff_client()
        with mock.patch('housing.views.price_model_reprice_summary', return_value=SUMMARY):
            location = self.submit(client).headers['Location']
            self.wait(client, location)
        plain = Client()
        plain.force_login(self.plain)
        self.assertEqual(plain.delete(location).status_code, 403)
        self.assertEqual(client.delete(location).status_code, 200)
        self.assertEqual(client.get(location).status_code, 404)
