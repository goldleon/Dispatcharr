# Merge migration for the upstream Dispatcharr v0.35.0 merge into the fork.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0033_merge_upstream_v0_33_0"),
        ("core", "0035_streamprofile_channel_name_tvg_id_placeholders"),
    ]

    operations = []
