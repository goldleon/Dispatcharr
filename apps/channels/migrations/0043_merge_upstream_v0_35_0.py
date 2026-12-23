# Merge migration for the upstream Dispatcharr v0.35.0 merge into the fork.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("dispatcharr_channels", "0041_merge_upstream_v0_33_0"),
        ("dispatcharr_channels", "0042_channelgroup_sort_order"),
    ]

    operations = []
