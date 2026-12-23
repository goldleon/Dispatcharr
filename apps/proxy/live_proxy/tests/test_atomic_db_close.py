"""Channel delete must not auto-stop proxy sessions; stop runs outside delete TX."""

from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TestCase

from apps.channels.models import Channel, ChannelGroup


class CleanRedisKeysUsesStandardCloseTests(SimpleTestCase):
    @patch("apps.proxy.live_proxy.server.close_old_connections")
    @patch(
        "apps.proxy.live_proxy.url_utils.Stream.objects.get",
        side_effect=Exception("no stream"),
    )
    @patch(
        "apps.proxy.live_proxy.url_utils.Channel.objects.get",
        side_effect=Exception("no channel"),
    )
    def test_clean_redis_keys_uses_close_old_connections(
        self, _channel_get, _stream_get, mock_close
    ):
        from apps.proxy.live_proxy.server import ProxyServer

        with patch(
            "apps.proxy.live_proxy.server.RedisClient.get_client",
            return_value=MagicMock(),
        ):
            server = ProxyServer()
        server.redis_client = MagicMock()
        server.redis_client.scan.return_value = (0, [])
        mock_close.reset_mock()

        server._clean_redis_keys("channel-uuid")

        mock_close.assert_called()
        self.assertGreaterEqual(mock_close.call_count, 1)


class UpdateStreamStatsUsesStandardCloseTests(SimpleTestCase):
    @patch("apps.proxy.live_proxy.services.channel_service.close_old_connections")
    @patch("apps.channels.models.Stream.objects.get", side_effect=Exception("missing"))
    def test_update_stream_stats_uses_close_old_connections(self, _stream_get, mock_close):
        from apps.proxy.live_proxy.services.channel_service import ChannelService

        result = ChannelService._update_stream_stats_in_db(123, ffmpeg_output_bitrate=1.0)

        self.assertFalse(result)
        mock_close.assert_called_once()


class ChannelDeleteDoesNotAutoStopTests(TestCase):
    def setUp(self):
        self.group = ChannelGroup.objects.create(name="Delete Proxy Group")
        self.channel = Channel.objects.create(
            channel_number=870.0,
            name="Playing Channel",
            channel_group=self.group,
        )

    @patch(
        "apps.proxy.live_proxy.services.channel_service.ChannelService.stop_channel"
    )
    def test_model_delete_does_not_stop_proxy(self, mock_stop):
        channel_id = self.channel.id

        self.channel.delete()

        mock_stop.assert_not_called()
        self.assertFalse(Channel.objects.filter(pk=channel_id).exists())


class InitializeChannelNameLookupTests(SimpleTestCase):
    @patch("apps.proxy.live_proxy.services.channel_service.close_old_connections")
    @patch("apps.proxy.live_proxy.services.channel_service.ProxyServer.get_instance")
    @patch("apps.channels.models.Stream.objects.filter")
    @patch("apps.channels.models.Channel.objects.select_related")
    def test_initialize_channel_loads_channel_and_stream_names(
        self, mock_channel_select, mock_stream_filter, mock_get_instance, _mock_close
    ):
        mock_server = MagicMock()
        mock_server.redis_client = None
        mock_server.initialize_channel.return_value = True
        mock_get_instance.return_value = mock_server

        # The override-aware channel name comes from get_effective_name().
        channel = MagicMock()
        channel.get_effective_name.return_value = "Test Channel"
        mock_channel_select.return_value.filter.return_value.first.return_value = channel
        mock_stream_filter.return_value.values_list.return_value.first.return_value = "Test Stream"

        from apps.proxy.live_proxy.services.channel_service import ChannelService

        success = ChannelService.initialize_channel(
            channel_id="7789c16c-0aab-4821-b2e0-be4a152cd126",
            stream_url="http://example.com/test.ts",
            user_agent="test-agent",
            stream_id=135344,
            channel_name=None,
            stream_name=None,
        )

        self.assertTrue(success)
        mock_server.initialize_channel.assert_called_once_with(
            "http://example.com/test.ts",
            "7789c16c-0aab-4821-b2e0-be4a152cd126",
            "test-agent",
            False,
            135344,
            channel_name="Test Channel",
            stream_name="Test Stream",
        )
