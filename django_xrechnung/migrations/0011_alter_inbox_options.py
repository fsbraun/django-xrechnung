"""Add manage_all_inboxes, the inbound counterpart of manage_all_invoices.

Until now the only way to see another user's inbox was to be a superuser, which
is too much to grant someone whose job is working a shared mailbox.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('django_xrechnung', '0010_artifacts_move_to_storage'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='inbox',
            options={'permissions': [('manage_all_inboxes', 'Can access inboxes and receipts belonging to any owner')], 'verbose_name': 'Inbox', 'verbose_name_plural': 'Inboxes'},
        ),
    ]
