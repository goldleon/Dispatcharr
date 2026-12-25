from unittest.mock import patch

from django.db.models.signals import post_delete, post_save, pre_delete
from django.test import SimpleTestCase

from apps.channels.models import Channel, Logo, Stream
from apps.proxy.signals import invalidate_proxy_cache_on_model_change
from core.models import StreamProfile, UserAgent


def _receivers(signal, sender):
    sync_receivers, async_receivers = signal._live_receivers(sender)
    return list(sync_receivers) + list(async_receivers)


class ProxySignalsTests(SimpleTestCase):
    def test_no_proxy_pre_delete_handler(self):
        """Deleting a row must not reach the live proxy through a signal."""
        for sender in (Logo, Channel, Stream, StreamProfile, UserAgent):
            modules = {getattr(r, "__module__", "") for r in _receivers(pre_delete, sender)}
            self.assertNotIn("apps.proxy.signals", modules)

    def test_cache_cleared_for_proxy_models(self):
        for sender in (Channel, Stream, StreamProfile, UserAgent):
            for signal in (post_save, post_delete):
                self.assertIn(invalidate_proxy_cache_on_model_change, _receivers(signal, sender))

    def test_cache_not_cleared_for_other_models(self):
        for signal in (post_save, post_delete):
            self.assertNotIn(invalidate_proxy_cache_on_model_change, _receivers(signal, Logo))

    def test_stats_only_save_keeps_cache(self):
        with patch("apps.proxy.signals.clear_proxy_caches") as clear:
            invalidate_proxy_cache_on_model_change(
                Stream, update_fields=frozenset({"stream_stats", "stream_stats_updated_at"})
            )
            clear.assert_not_called()
            invalidate_proxy_cache_on_model_change(Stream, update_fields=frozenset({"name"}))
            invalidate_proxy_cache_on_model_change(Stream, update_fields=None)
            invalidate_proxy_cache_on_model_change(Stream)  # post_delete
        self.assertEqual(clear.call_count, 3)
