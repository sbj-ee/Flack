from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('chat', '0017_messagebookmark'),
    ]

    operations = [
        migrations.AddField(
            model_name='userstatus',
            name='birth_date',
            field=models.DateField(blank=True, help_text='Required at registration; user must be 21+', null=True),
        ),
    ]
