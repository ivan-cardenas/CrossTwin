"""Phase 4 at /ogc/v1: rate limits, deprecation headers, bearer tokens for scripts."""
from datetime import date, timedelta
from io import StringIO
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import caches
from django.core.management import CommandError, call_command
from django.test import Client, SimpleTestCase, override_settings
from django.utils import timezone

from ogcapi import deprecations
from ogcapi.config import API_VERSION
from ogcapi.deprecations import Deprecation
from ogcapi.models import ApiToken
from ogcapi.tests.base import OgcApiDbTestCase, OgcApiTestCase

LIMITS = {**settings.OGC_API, 'RATE_DEFAULT': '3/m', 'RATE_PROCESSES': '2/m'}
EXECUTE = '/ogc/v1/processes/{}/execution'


@override_settings(RATE_LIMIT_ENABLED=True, OGC_API=LIMITS)
class RateLimitTests(OgcApiDbTestCase):
    def setUp(self):
        caches['default'].clear()
        clock = mock.patch('core.ratelimit.time')
        clock.start().time.return_value = 1200.0
        self.addCleanup(clock.stop)

    def test_default_limit_gives_429_with_retry_after(self):
        responses = [self.client.get('/ogc/v1/conformance') for _ in range(4)]
        self.assertEqual([r.status_code for r in responses], [200, 200, 200, 429])
        self.assertEqual([r['X-Rate-Limit-Remaining'] for r in responses], ['2', '1', '0', '0'])
        self.assertEqual(responses[0]['X-Rate-Limit-Limit'], '3')
        blocked = responses[3]
        self.assertEqual(blocked.json()['code'], 'TooManyRequests')
        self.assertEqual(blocked['Retry-After'], blocked['X-Rate-Limit-Reset'])
        self.assertEqual(blocked['API-Version'], API_VERSION)

    def test_open_what_if_has_its_own_lower_limit(self):
        post = lambda: self.client.post(EXECUTE.format('housing-indicators'), data='{}',
                                        content_type='application/json')
        self.assertEqual([post().status_code == 429 for _ in range(3)], [False, False, True])
        # the what-if budget is separate from the general one
        self.assertEqual(self.client.get('/ogc/v1/conformance').status_code, 200)

    def test_clients_have_their_own_budget(self):
        for _ in range(4):
            self.client.get('/ogc/v1/conformance', REMOTE_ADDR='10.0.0.1')
        self.assertEqual(self.client.get('/ogc/v1/conformance', REMOTE_ADDR='10.0.0.1').status_code, 429)
        self.assertEqual(self.client.get('/ogc/v1/conformance', REMOTE_ADDR='10.0.0.2').status_code, 200)

    def test_staff_is_exempt(self):
        client = Client()
        client.force_login(get_user_model().objects.create_user('rl-staff', password='x', is_staff=True))
        self.assertEqual({client.get('/ogc/v1/conformance').status_code for _ in range(6)}, {200})

    def test_a_not_modified_answer_still_shows_the_budget(self):
        etag = self.client.get('/ogc/v1/conformance')['ETag']
        again = self.client.get('/ogc/v1/conformance', HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again['X-Rate-Limit-Remaining'], '1')

    @override_settings(OGC_API={**LIMITS, 'RATE_DEFAULT': ''})
    def test_empty_limit_means_unlimited(self):
        self.assertEqual({self.client.get('/ogc/v1/conformance').status_code for _ in range(6)}, {200})


class DeprecationHeaderTests(SimpleTestCase):
    def test_nothing_is_deprecated_yet(self):
        self.assertEqual(deprecations.DEPRECATIONS, ())
        self.assertEqual(deprecations.headers_for('/conformance', 'https://x/ogc/v1'), {})

    def test_warning_sunset_and_successor(self):
        item = Deprecation(r'^/old(/.*)?$', date(2027, 6, 30), 'Use "new".', 'https://x/ogc/v1/new')
        headers = deprecations.headers_for('/old/1', 'https://x/ogc/v1', (item,))
        self.assertEqual(headers['Warning'], '299 https://x/ogc/v1 "Use \\"new\\". Removal on 2027-06-30."')
        self.assertEqual(headers['Sunset'], 'Wed, 30 Jun 2027 00:00:00 GMT')
        self.assertEqual(headers['Link'], '<https://x/ogc/v1/new>; rel="successor-version"')
        self.assertEqual(deprecations.headers_for('/other', 'https://x/ogc/v1', (item,)), {})

    def test_no_successor_no_link(self):
        item = Deprecation(r'^/old$', date(2027, 1, 1), 'Gone soon.')
        self.assertNotIn('Link', deprecations.headers_for('/old', 'e', (item,)))


class DeprecationInResponsesTests(OgcApiTestCase):
    ITEM = Deprecation(r'^/(conformance|nope)$', date(2027, 6, 30), 'Use /collections.')

    def test_every_response_of_a_deprecated_path_carries_the_warning(self):
        with mock.patch.object(deprecations, 'DEPRECATIONS', (self.ITEM,)):
            ok = self.client.get('/ogc/v1/conformance')
            missing = self.client.get('/ogc/v1/nope')
            other = self.client.get('/ogc/v1/collections')
        self.assertEqual((ok.status_code, missing.status_code), (200, 404))
        for response in (ok, missing):
            self.assertTrue(response['Warning'].startswith('299 '), response['Warning'])
            self.assertTrue(response['Warning'].split()[1].endswith('/v1'))
            self.assertIn('2027-06-30', response['Warning'])
            self.assertEqual(response['Sunset'], 'Wed, 30 Jun 2027 00:00:00 GMT')
        self.assertNotIn('Warning', other)

    def test_not_modified_keeps_the_warning(self):
        with mock.patch.object(deprecations, 'DEPRECATIONS', (self.ITEM,)):
            etag = self.client.get('/ogc/v1/conformance')['ETag']
            again = self.client.get('/ogc/v1/conformance', HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(again.status_code, 304)
        self.assertIn('Warning', again)


class BearerTokenTests(OgcApiDbTestCase):
    def setUp(self):
        User = get_user_model()
        self.staff = User.objects.create_user('tok-staff', password='x', is_staff=True)
        self.plain = User.objects.create_user('tok-plain', password='x')
        self.row, self.raw = ApiToken.issue(self.staff, 'script', days=30)

    def get(self, path='/ogc/v1/jobs', token=None, **extra):
        headers = {'HTTP_AUTHORIZATION': f'Bearer {token or self.raw}'} if token != '' else {}
        return Client(enforce_csrf_checks=True).get(path, **headers, **extra)

    def test_only_the_hash_is_stored(self):
        self.assertTrue(self.raw.startswith('ct_'))
        self.assertEqual(self.row.token_hash, ApiToken.hash(self.raw))
        self.assertNotIn(self.raw, self.row.token_hash)
        self.assertEqual(self.row.token_start, self.raw[:8])

    def test_token_opens_the_staff_only_job_list_without_a_session(self):
        self.assertEqual(Client().get('/ogc/v1/jobs').status_code, 401)
        self.assertEqual(self.get().status_code, 200)

    def test_token_write_needs_no_csrf_token(self):
        # A session would be refused here (CSRF); the token is not a cookie.
        client = Client(enforce_csrf_checks=True)
        response = client.delete('/ogc/v1/jobs/missing', HTTP_AUTHORIZATION=f'Bearer {self.raw}')
        self.assertNotIn(response.status_code, (401, 403))
        client.force_login(self.staff)
        self.assertEqual(client.delete('/ogc/v1/jobs/missing').status_code, 403)

    def test_token_of_a_non_staff_user_is_forbidden(self):
        _, raw = ApiToken.issue(self.plain, 'plain')
        self.assertEqual(self.get(token=raw).status_code, 403)

    def test_bad_tokens_are_401_with_www_authenticate(self):
        ApiToken.objects.filter(pk=self.row.pk).update(expires=timezone.now() - timedelta(days=1))
        expired = self.get()
        revoked_row, revoked_raw = ApiToken.issue(self.staff, 'r')
        ApiToken.objects.filter(pk=revoked_row.pk).update(revoked=True)
        inactive_row, inactive_raw = ApiToken.issue(self.plain, 'i')
        get_user_model().objects.filter(pk=self.plain.pk).update(is_active=False)
        for response in (expired, self.get(token=revoked_raw), self.get(token=inactive_raw),
                         self.get(token='ct_unknown')):
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response['WWW-Authenticate'], 'Bearer error="invalid_token"')
            self.assertEqual(response['API-Version'], API_VERSION)

    def test_a_bad_token_is_refused_even_on_open_endpoints(self):
        self.assertEqual(self.get('/ogc/v1/conformance', token='ct_unknown').status_code, 401)

    def test_token_in_the_url_is_ignored(self):
        response = Client().get(f'/ogc/v1/jobs?access_token={self.raw}&token={self.raw}')
        self.assertEqual(response.status_code, 401)

    def test_last_used_is_set_and_touched_at_most_once_a_minute(self):
        self.assertIsNone(self.row.last_used)
        self.get()
        first = ApiToken.objects.get(pk=self.row.pk).last_used
        self.assertIsNotNone(first)
        self.get()
        self.assertEqual(ApiToken.objects.get(pk=self.row.pk).last_used, first)

    def test_non_bearer_authorization_falls_back_to_the_session(self):
        response = Client().get('/ogc/v1/jobs', HTTP_AUTHORIZATION='Basic dXNlcjpwdw==')
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('WWW-Authenticate', response)


class TokenCommandTests(OgcApiDbTestCase):
    def run_command(self, *args):
        out = StringIO()
        call_command('ogc_token', *args, stdout=out)
        return out.getvalue()

    def test_create_list_revoke(self):
        get_user_model().objects.create_user('cmd-staff', password='x', is_staff=True)
        created = self.run_command('create', 'cmd-staff', '--name', 'nightly', '--days', '5')
        raw = created.strip().splitlines()[-1]
        self.assertTrue(raw.startswith('ct_'))
        row = ApiToken.objects.get(name='nightly')
        self.assertEqual(row.token_hash, ApiToken.hash(raw))
        self.assertAlmostEqual((row.expires - timezone.now()).days, 4, delta=1)
        listing = self.run_command('list')
        self.assertIn('nightly', listing)
        self.assertIn('active', listing)
        self.assertNotIn(raw, listing)
        self.run_command('revoke', str(row.pk))
        self.assertIn('revoked', self.run_command('list'))

    def test_zero_days_never_expires(self):
        get_user_model().objects.create_user('cmd-staff2', password='x', is_staff=True)
        self.run_command('create', 'cmd-staff2', '--name', 'forever', '--days', '0')
        self.assertIsNone(ApiToken.objects.get(name='forever').expires)

    def test_refuses_non_staff_and_unknown_users(self):
        get_user_model().objects.create_user('cmd-plain', password='x')
        with self.assertRaises(CommandError):
            self.run_command('create', 'cmd-plain', '--name', 'x')
        with self.assertRaises(CommandError):
            self.run_command('create', 'nobody', '--name', 'x')
        with self.assertRaises(CommandError):
            self.run_command('revoke', '999999')
