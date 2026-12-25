"""Per-peer budget for clients that claim many IPs in forwarded headers.

With DISPATCHARR_TRUSTED_PROXIES unset, get_client_ip trusts X-Forwarded-For
and X-Real-IP from any private peer. nginx hands Django the real connecting
address as REMOTE_ADDR, so a LAN client talking to Dispatcharr directly (or
any client, when Docker hides source addresses behind a private gateway) can
claim a new client IP per request and get a fresh per-IP budget each time.
All the IPs one such peer claims share a second budget, PEER_BUDGET_MULTIPLIER
times the per-IP one. Setting the variable turns that budget off.
"""

import os
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import RequestFactory, TestCase
from rest_framework.settings import api_settings
from rest_framework.test import APIClient

from apps.accounts.throttling import (
    PEER_BUDGET_MULTIPLIER,
    XcFailedAuthRateThrottle,
)
from dispatcharr.utils import implicit_proxy_peer

User = get_user_model()

TRUSTED_PROXIES_ENV = "DISPATCHARR_TRUSTED_PROXIES"
LAN_PEER = "192.168.1.50"
LOGIN_LIMIT = int(api_settings.DEFAULT_THROTTLE_RATES["login"].split("/")[0])
XC_LIMIT = int(api_settings.DEFAULT_THROTTLE_RATES["xc_auth"].split("/")[0])
TOKEN_URL = "/api/accounts/token/"


def _fake_ip(i):
    return f"198.51.{i // 250}.{i % 250 + 1}"


def _env_without_trusted_proxies():
    env = dict(os.environ)
    env.pop(TRUSTED_PROXIES_ENV, None)
    return env


class ImplicitProxyPeerTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _request(self, **meta):
        return self.factory.get("/", **meta)

    def test_lan_peer_claiming_another_ip_is_reported(self):
        with mock.patch.dict(os.environ, _env_without_trusted_proxies(), clear=True):
            request = self._request(
                REMOTE_ADDR=LAN_PEER, HTTP_X_FORWARDED_FOR="203.0.113.9"
            )
            self.assertEqual(implicit_proxy_peer(request), LAN_PEER)

    def test_spoofed_x_real_ip_is_reported(self):
        with mock.patch.dict(os.environ, _env_without_trusted_proxies(), clear=True):
            request = self._request(REMOTE_ADDR=LAN_PEER, HTTP_X_REAL_IP="10.9.9.9")
            self.assertEqual(implicit_proxy_peer(request), LAN_PEER)

    def test_lan_peer_without_headers_is_not_reported(self):
        with mock.patch.dict(os.environ, _env_without_trusted_proxies(), clear=True):
            self.assertIsNone(implicit_proxy_peer(self._request(REMOTE_ADDR=LAN_PEER)))

    def test_public_peer_is_not_reported(self):
        with mock.patch.dict(os.environ, _env_without_trusted_proxies(), clear=True):
            request = self._request(
                REMOTE_ADDR="203.0.113.7", HTTP_X_FORWARDED_FOR="198.51.100.1"
            )
            self.assertIsNone(implicit_proxy_peer(request))

    def test_explicitly_trusted_proxy_is_not_reported(self):
        with mock.patch.dict(os.environ, {TRUSTED_PROXIES_ENV: LAN_PEER}):
            request = self._request(
                REMOTE_ADDR=LAN_PEER, HTTP_X_FORWARDED_FOR="203.0.113.9"
            )
            self.assertIsNone(implicit_proxy_peer(request))


class LoginPeerBudgetTests(TestCase):
    def setUp(self):
        cache.clear()
        self.api = APIClient()
        User.objects.create_superuser(
            username="victim", password="correct-password", user_level=10
        )
        patcher = mock.patch.dict(os.environ, _env_without_trusted_proxies(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        cache.clear()

    def _post(self, forwarded_for, remote_addr=LAN_PEER):
        return self.api.post(
            TOKEN_URL,
            {"username": "victim", "password": "wrong-password"},
            format="json",
            REMOTE_ADDR=remote_addr,
            HTTP_X_FORWARDED_FOR=forwarded_for,
        )

    def test_rotating_forwarded_for_from_one_lan_peer_is_capped(self):
        peer_limit = LOGIN_LIMIT * PEER_BUDGET_MULTIPLIER
        for i in range(peer_limit):
            response = self._post(_fake_ip(i))
            self.assertNotEqual(response.status_code, 429, f"attempt {i}")

        response = self._post(_fake_ip(peer_limit))
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response)

    def test_peer_budget_lockout_is_logged_once_against_the_peer(self):
        peer_limit = LOGIN_LIMIT * PEER_BUDGET_MULTIPLIER
        for i in range(peer_limit):
            self._post(_fake_ip(i))

        with mock.patch("core.utils.log_system_event") as log_event, mock.patch(
            "core.utils.notify_login_rate_limit_inbox"
        ):
            for i in range(peer_limit, peer_limit + 5):
                self.assertEqual(self._post(_fake_ip(i)).status_code, 429)

        lockouts = [
            c for c in log_event.call_args_list
            if c.kwargs.get("reason") == "Login rate limited"
        ]
        self.assertEqual(len(lockouts), 1)
        self.assertEqual(lockouts[0].kwargs["client_ip"], LAN_PEER)

    def test_other_peers_keep_their_budget(self):
        peer_limit = LOGIN_LIMIT * PEER_BUDGET_MULTIPLIER
        for i in range(peer_limit + 1):
            self._post(_fake_ip(i))

        response = self._post(_fake_ip(0), remote_addr="192.168.1.51")
        self.assertNotEqual(response.status_code, 429)

    def test_explicit_trusted_proxy_has_no_peer_budget(self):
        peer_limit = LOGIN_LIMIT * PEER_BUDGET_MULTIPLIER
        with mock.patch.dict(os.environ, {TRUSTED_PROXIES_ENV: LAN_PEER}):
            for i in range(peer_limit + 1):
                response = self._post(_fake_ip(i))
                self.assertNotEqual(response.status_code, 429, f"attempt {i}")

    def test_per_ip_limit_still_applies_first(self):
        for _ in range(LOGIN_LIMIT):
            self.assertNotEqual(self._post("203.0.113.9").status_code, 429)
        self.assertEqual(self._post("203.0.113.9").status_code, 429)


class XcFailedAuthPeerBudgetTests(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()
        patcher = mock.patch.dict(os.environ, _env_without_trusted_proxies(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        cache.clear()

    def _request(self, i):
        return self.factory.get(
            "/live/a/b/1.ts", REMOTE_ADDR=LAN_PEER, HTTP_X_FORWARDED_FOR=_fake_ip(i)
        )

    def test_rotating_ips_share_the_peer_budget(self):
        peer_limit = XC_LIMIT * PEER_BUDGET_MULTIPLIER
        crossed = []
        for i in range(peer_limit):
            request = self._request(i)
            self.assertFalse(XcFailedAuthRateThrottle().is_limited(request), i)
            crossed.append(XcFailedAuthRateThrottle().record_failure(request))

        # Only the failure that filled the peer budget reports a trip.
        self.assertEqual(crossed.count(True), 1)
        self.assertTrue(crossed[-1])

        throttle = XcFailedAuthRateThrottle()
        self.assertTrue(throttle.is_limited(self._request(peer_limit)))
        self.assertIsNotNone(throttle.wait())

    def test_client_seen_directly_is_unaffected_by_the_peer_budget(self):
        for i in range(XC_LIMIT * PEER_BUDGET_MULTIPLIER):
            XcFailedAuthRateThrottle().record_failure(self._request(i))

        # The peer itself, sending no forwarded headers, keeps its own budget.
        direct = self.factory.get("/live/a/b/1.ts", REMOTE_ADDR=LAN_PEER)
        self.assertFalse(XcFailedAuthRateThrottle().is_limited(direct))
