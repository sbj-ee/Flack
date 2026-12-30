from django.db import migrations


def reset_invalid_avatar_presets(apps, schema_editor):
    UserStatus = apps.get_model('chat', 'UserStatus')
    qs = UserStatus.objects.using(schema_editor.connection.alias)
    allowed = {None, '', 'alien_blue', 'alien_green', 'alien_orange', 'alien_pink', 'alien_purple'}
    invalid_ids = [
        pk for pk, value in qs.values_list('pk', 'avatar_preset').iterator()
        if value not in allowed
    ]
    for start in range(0, len(invalid_ids), 500):
        qs.filter(pk__in=invalid_ids[start:start + 500]).update(avatar_preset=None)


class Migration(migrations.Migration):

    dependencies = [
        ('chat', '0033_avatar_preset_choices'),
    ]

    operations = [
        migrations.RunPython(reset_invalid_avatar_presets, migrations.RunPython.noop),
    ]
