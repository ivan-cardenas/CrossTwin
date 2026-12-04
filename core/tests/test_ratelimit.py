"""core/ratelimit.py: fixed-window limits per client, staff exempt."""
from unittest import mock

from django.contrib.auth.models import AnonymousUser, User
from django.core.cache import caches
from django.test import RequestFactory, SimpleTestCase, override_settings

from core import ratelimit


def request(addr='10.0.0.1', user=None, **meta):
    req = RequestFactory().get('/', REMOTE_ADDR=addr, **meta)
    req.user = user or AnonymousUser()
    return req


class ParseRateTests(SimpleTestCase):
    def test_units(self):
        self.assertEqual(ratelimit.parse_rate('60/m'), (60, 60))
        self.assertEqual(ratelimit.parse_rate('10/30s'), (10, 30))
        self.assertEqual(ratelimit.parse_rate(' 1000 / h '), (1000, 3600))
        self.assertEqual(ratelimit.parse_rate('5/2d'), (5, 172800))

    def test_invalid(self):
        for bad in ('', 'x', '60', '0/m', '60/w', '60/m/m'):
            with self.assertRaises(ValueError, msg=bad):
                ratelimit.parse_rate(bad)


@override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMIT_IP_HEADER='')
class HitTests(SimpleTestCase):
    def setUp(self):
        caches['default'].clear()
        clock = mock.patch('core.ratelimit.time')
        self.time = clock.start()
        self.addCleanup(clock.stop)
        self.time.time.return_value = 1200.0   # start of a 60 s window

    def test_counts_down_then_blocks(self):
        results = [ratelimit.hit('t', request(), '3/m') for _ in range(4)]
        self.assertEqual([r.allowed for r in results], [True, True, True, False])
        self.assertEqual([r.remaining for r in results], [2, 1, 0, 0])
        self.assertEqual(results[0].limit, 3)

    def test_headers_and_retry_after(self):
        self.time.time.return_value = 1220.0   # 20 s into the window
        for _ in range(3):
            last = ratelimit.hit('t', request(), '3/m')
        blocked = ratelimit.hit('t', request(), '3/m')
        self.assertEqual(last.headers(), {'X-Rate-Limit-Limit': '3', 'X-Rate-Limit-Remaining': '0',
                                          'X-Rate-Limit-Reset': '40'})
        self.assertEqual(blocked.headers()['Retry-After'], '40')
        self.assertNotIn('Retry-After', last.headers())

    def test_next_window_starts_fresh(self):
        for _ in range(4):
            ratelimit.hit('t', request(), '3/m')
        self.time.time.return_value = 1260.0
        self.assertTrue(ratelimit.hit('t', request(), '3/m').allowed)

    def test_clients_and_scopes_are_separate(self):
        for _ in range(3):
            ratelimit.hit('a', request('10.0.0.1'), '3/m')
        self.assertFalse(ratelimit.hit('a', request('10.0.0.1'), '3/m').remaining)
        self.assertEqual(ratelimit.hit('a', request('10.0.0.2'), '3/m').remaining, 2)
        self.assertEqual(ratelimit.hit('b', request('10.0.0.1'), '3/m').remaining, 2)

    def test_staff_is_exempt(self):
        staff = User(username='s', is_staff=True)
        self.assertIsNone(ratelimit.hit('t', request(user=staff), '1/m'))
        plain = User(username='p')
        self.assertIsNotNone(ratelimit.hit('t', request(user=plain), '1/m'))

    def test_empty_spec_is_off(self):
        self.assertIsNone(ratelimit.hit('t', request(), ''))

    @override_settings(RATE_LIMIT_ENABLED=False)
    def test_switched_off(self):
        self.assertIsNone(ratelimit.hit('t', request(), '1/m'))

    @override_settings(RATE_LIMIT_IP_HEADER='HTTP_X_FORWARDED_FOR', RATE_LIMIT_TRUSTED_PROXIES=1)
    def test_proxy_header_names_the_client(self):
        one = request(HTTP_X_FORWARDED_FOR='203.0.113.5')
        two = request(HTTP_X_FORWARDED_FOR='203.0.113.6')
        self.assertEqual(ratelimit.client_id(one), '203.0.113.5')
        ratelimit.hit('t', one, '1/m')
        self.assertFalse(ratelimit.hit('t', one, '1/m').allowed)
        self.assertTrue(ratelimit.hit('t', two, '1/m').allowed)
        self.assertEqual(ratelimit.client_id(request('10.0.0.3')), '10.0.0.3')   # header absent: the address

    @override_settings(RATE_LIMIT_IP_HEADER='HTTP_X_FORWARDED_FOR', RATE_LIMIT_TRUSTED_PROXIES=1)
    def test_a_spoofed_left_part_cannot_dodge_the_limit(self):
        # The proxy appends the real address; whatever the client put in front is ignored.
        first = request(HTTP_X_FORWARDED_FOR='1.1.1.1, 203.0.113.5')
        second = request(HTTP_X_FORWARDED_FOR='2.2.2.2, 203.0.113.5')
        self.assertEqual(ratelimit.client_id(first), ratelimit.client_id(second))
        ratelimit.hit('t', first, '1/m')
        self.assertFalse(ratelimit.hit('t', second, '1/m').allowed)

    @override_settings(RATE_LIMIT_IP_HEADER='HTTP_X_FORWARDED_FOR', RATE_LIMIT_TRUSTED_PROXIES=2)
    def test_two_proxies_in_front(self):
        # client -> CDN (appends the client) -> our proxy (appends the CDN) -> Django
        req = request(HTTP_X_FORWARDED_FOR='9.9.9.9, 203.0.113.5, 198.51.100.7')
        self.assertEqual(ratelimit.client_id(req), '203.0.113.5')

    @override_settings(RATE_LIMIT_IP_HEADER='HTTP_X_FORWARDED_FOR', RATE_LIMIT_TRUSTED_PROXIES=3)
    def test_too_short_or_invalid_header_falls_back_to_the_connection_address(self):
        short = request('10.0.0.4', HTTP_X_FORWARDED_FOR='203.0.113.5, 198.51.100.7')
        self.assertEqual(ratelimit.client_id(short), '10.0.0.4')
        with override_settings(RATE_LIMIT_TRUSTED_PROXIES=1):
            junk = request('10.0.0.4', HTTP_X_FORWARDED_FOR='not-an-address')
            self.assertEqual(ratelimit.client_id(junk), '10.0.0.4')
            v6 = request(HTTP_X_FORWARDED_FOR='2001:DB8::1')
            self.assertEqual(ratelimit.client_id(v6), '2001:db8::1')   # normalised: one key per address


class ForwardedClientTests(SimpleTestCase):
    def test_counts_from_the_right(self):
        self.assertEqual(ratelimit.forwarded_client('a, 1.1.1.1, 2.2.2.2', 1), '2.2.2.2')
        self.assertEqual(ratelimit.forwarded_client('a, 1.1.1.1, 2.2.2.2', 2), '1.1.1.1')
        self.assertIsNone(ratelimit.forwarded_client('2.2.2.2', 2))
        self.assertIsNone(ratelimit.forwarded_client('', 1))
        self.assertIsNone(ratelimit.forwarded_client('2.2.2.2', 0))
