from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('chat', '0022_geofenceallowlist_geofencerule'),
    ]

    operations = [
        migrations.AddField(
            model_name='userstatus',
            name='theme',
            field=models.CharField(
                choices=[('agua', 'Agua'), ('groovy', 'Groovy')],
                default='agua',
                help_text='UI color theme.',
                max_length=20,
            ),
        ),
    ]
