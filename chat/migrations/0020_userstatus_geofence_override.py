from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('chat', '0019_userstatus_city_state'),
    ]

    operations = [
        migrations.AddField(
            model_name='userstatus',
            name='geofence_override',
            field=models.BooleanField(
                default=False,
                help_text='Allow this user to connect from any location, bypassing the geofence.',
            ),
        ),
    ]
