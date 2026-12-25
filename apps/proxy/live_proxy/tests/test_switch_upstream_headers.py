"""A stream switch must rebuild the upstream headers for the new stream.

The StreamManager builds its User-Agent, profile User-Agent bundle and the
stream's Referer/Origin/custom headers when the channel starts. A switch to a
stream from another M3U account (failover or manual) must send that account's
User-Agent and must not carry the previous stream's headers to the new
provider.
"""
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.proxy.live_proxy.input.manager import StreamManager
from apps.proxy.live_proxy.tests.test_event_stream_attribution import (
    _make_switchable_manager,
)

STREAM_EXTRA = {
    100: {
        "http_referrer": "https://old-provider.example/player",
        "http_origin": None,
        "custom_headers": {"X-Token": "old-secret"},
    },
    200: {"http_referrer": None, "http_origin": None, "custom_headers": None},
    300: {
        "http_referrer": None,
        "http_origin": "https://new-provider.example",
        "custom_headers": {"X-New": "1"},
    },
}


def _patch_cache(profile_data=None, ua_data=None):
    return [
        patch(
            "apps.proxy.live_proxy.cache.get_stream_profile_data",
            return_value=profile_data,
        ),
        patch(
            "apps.proxy.live_proxy.cache.get_user_agent_data",
            return_value=ua_data,
        ),
        patch(
            "apps.proxy.live_proxy.cache.get_stream_extra_data",
            side_effect=lambda sid: STREAM_EXTRA.get(sid),
        ),
    ]


class _CachePatched(SimpleTestCase):
    profile_data = None
    ua_data = None

    def setUp(self):
        for p in _patch_cache(self.profile_data, self.ua_data):
            p.start()
            self.addCleanup(p.stop)

    def _manager_on_stream_100(self):
        sm = _make_switchable_manager(current_stream_id=100)
        sm.user_agent = "OldAccountUA/1.0"
        sm.ssl_verify = True
        sm._rebuild_upstream_headers(100, sm.user_agent)
        return sm

    def _switch(self, sm, stream_id, user_agent=None):
        with patch.object(StreamManager, "_close_connection"), patch.object(
            StreamManager, "_clear_connection_failure_history"
        ), patch("apps.channels.models.Channel.objects"), patch(
            "django.db.connection"
        ), patch("apps.proxy.live_proxy.input.manager.log_system_event"):
            self.assertTrue(
                sm.update_url(
                    f"http://next/{stream_id}", stream_id, 7,
                    reason="manual", user_agent=user_agent,
                )
            )


class SwitchRebuildsHeadersTests(_CachePatched):
    def test_initial_headers_include_old_stream_headers(self):
        sm = self._manager_on_stream_100()
        self.assertEqual(sm.upstream_headers["User-Agent"], "OldAccountUA/1.0")
        self.assertEqual(sm.upstream_headers["Referer"], "https://old-provider.example/player")
        self.assertEqual(sm.upstream_headers["Origin"], "https://old-provider.example")
        self.assertEqual(sm.upstream_headers["X-Token"], "old-secret")

    def test_switch_uses_new_account_user_agent(self):
        sm = self._manager_on_stream_100()
        self._switch(sm, 200, user_agent="NewAccountUA/2.0")
        self.assertEqual(sm.user_agent, "NewAccountUA/2.0")
        self.assertEqual(sm.upstream_headers["User-Agent"], "NewAccountUA/2.0")

    def test_switch_drops_previous_stream_headers(self):
        sm = self._manager_on_stream_100()
        self._switch(sm, 200, user_agent="NewAccountUA/2.0")
        self.assertNotIn("Referer", sm.upstream_headers)
        self.assertNotIn("Origin", sm.upstream_headers)
        self.assertNotIn("X-Token", sm.upstream_headers)

    def test_switch_applies_new_stream_headers(self):
        sm = self._manager_on_stream_100()
        self._switch(sm, 300, user_agent="NewAccountUA/2.0")
        self.assertEqual(sm.upstream_headers["Origin"], "https://new-provider.example")
        self.assertEqual(sm.upstream_headers["X-New"], "1")
        self.assertNotIn("X-Token", sm.upstream_headers)

    def test_switch_without_user_agent_keeps_current_one(self):
        sm = self._manager_on_stream_100()
        self._switch(sm, 200)
        self.assertEqual(sm.upstream_headers["User-Agent"], "OldAccountUA/1.0")
        self.assertNotIn("X-Token", sm.upstream_headers)

    def test_privacy_strip_still_applies_after_switch(self):
        STREAM_EXTRA[400] = {
            "http_referrer": None,
            "http_origin": None,
            "custom_headers": {"X-Forwarded-For": "10.0.0.1", "X-Real-IP": "10.0.0.1"},
        }
        self.addCleanup(STREAM_EXTRA.pop, 400)
        sm = self._manager_on_stream_100()
        self._switch(sm, 400, user_agent="NewAccountUA/2.0")
        lowered = {k.lower() for k in sm.upstream_headers}
        self.assertNotIn("x-forwarded-for", lowered)
        self.assertNotIn("x-real-ip", lowered)
        self.assertNotIn("Accept-Encoding", sm.upstream_headers)


class ProfileUserAgentWinsTests(_CachePatched):
    """A User-Agent set on the stream profile overrides the account's, before and after a switch."""

    profile_data = {"ssl_verify": True, "user_agent_id": 5}
    ua_data = {"user_agent": "ProfileUA/9.9", "headers": {}}

    def test_profile_user_agent_survives_switch(self):
        sm = self._manager_on_stream_100()
        self.assertEqual(sm.upstream_headers["User-Agent"], "ProfileUA/9.9")
        self._switch(sm, 200, user_agent="NewAccountUA/2.0")
        self.assertEqual(sm.upstream_headers["User-Agent"], "ProfileUA/9.9")
        # FFmpeg builds its command from self.user_agent, which follows the account.
        self.assertEqual(sm.user_agent, "NewAccountUA/2.0")


class FailoverPassesUserAgentTests(SimpleTestCase):
    @patch(
        "apps.proxy.live_proxy.input.manager.get_stream_info_for_switch",
        return_value={
            "url": "http://next/200",
            "user_agent": "NewAccountUA/2.0",
            "transcode": False,
            "stream_profile": 1,
            "stream_name": "Feed B",
        },
    )
    @patch("apps.proxy.live_proxy.input.manager.get_alternate_streams")
    @patch.object(StreamManager, "update_url", return_value=True)
    def test_try_next_stream_passes_new_user_agent(self, mock_update, mock_alts, _info):
        mock_alts.return_value = [{"stream_id": 200, "profile_id": 7}]
        sm = _make_switchable_manager(current_stream_id=100)
        with patch("apps.proxy.live_proxy.input.manager.log_system_event"):
            self.assertTrue(sm._try_next_stream(reason="buffering_timeout"))
        self.assertEqual(mock_update.call_args.kwargs["user_agent"], "NewAccountUA/2.0")
