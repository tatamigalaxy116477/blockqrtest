from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0003_profile'),
    ]

    operations = [
        migrations.AddField(
            model_name='academicdocument',
            name='chain_status',
            field=models.CharField(
                choices=[('pending', 'Pending'), ('confirmed', 'Confirmed'), ('failed', 'Failed')],
                default='pending',
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name='academicdocument',
            name='chain_tx_hash',
            field=models.CharField(blank=True, max_length=66),
        ),
        migrations.AddField(
            model_name='academicdocument',
            name='chain_block_number',
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
    ]
