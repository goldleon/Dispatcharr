"""Signal handlers for the proxy app, connected from ``ProxyConfig.ready()``.

There is deliberately no ``pre_delete`` handler here. An earlier one listened to
every model's deletes and stopped every running channel. It only stayed harmless
because nothing imported this module; once connected, deleting anything (a logo,
an EPG source, a user) would have cut all live streams. Deleting a
channel stops its own streams explicitly in the channels API before the row is
removed.
"""
from django.db.models.signals import post_delete, post_save

from apps.proxy.live_proxy.cache import clear_proxy_caches


# Saves that touch only these fields change nothing the caches hold. Stream
# workers write probe stats on every stream start, so skip those.
_STATS_ONLY_FIELDS = frozenset({"stream_stats", "stream_stats_updated_at"})


def invalidate_proxy_cache_on_model_change(sender, update_fields=None, **kwargs):
    """Clear this process's live proxy lookup caches after a relevant change."""
    if update_fields and set(update_fields) <= _STATS_ONLY_FIELDS:
        return
    clear_proxy_caches()


def connect_signals():
    """Clear the proxy caches only when a model they read from changes."""
    from apps.channels.models import Channel, Stream
    from core.models import StreamProfile, UserAgent

    for model in (Channel, Stream, StreamProfile, UserAgent):
        for signal, name in ((post_save, "post_save"), (post_delete, "post_delete")):
            signal.connect(
                invalidate_proxy_cache_on_model_change,
                sender=model,
                dispatch_uid=f"proxy_cache_{name}_{model.__name__}",
            )
