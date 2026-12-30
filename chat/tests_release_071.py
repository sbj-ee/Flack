import importlib
import json
from html.parser import HTMLParser
from unittest.mock import AsyncMock, patch

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.apps import apps
from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from asgi import application
from .consumers import ChatConsumer
from .forms import UserProfileForm
from .models import Channel, Message, Reaction, UserStatus
from .reaction_validation import MAX_REACTION_LENGTH, is_valid_reaction_emoji
from .test_utils import PresenceTestCase, aclose

IN_MEMORY = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}
PRESETS = ['alien_blue', 'alien_green', 'alien_orange', 'alien_pink', 'alien_purple']
INVALID_EMOJIS = [
    '<b>x</b>', "'", '', 'hello', '1', chr(0x200D), chr(0xFE0F), None, 123, True,
    ['👍'], {'emoji': '👍'}, '👍' * (MAX_REACTION_LENGTH + 1),
]


class Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items = []

    def handle_starttag(self, tag, attrs):
        self.items.append((tag, dict(attrs)))


def elements(html):
    parser = Elements()
    parser.feed(html)
    return parser.items


class Fixture:
    def setUp(self):
        super().setUp()
        self.user = User.objects.create(username='alice')
        self.other = User.objects.create(username='bob')
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'test-password')
        self.channel = Channel.objects.create(name='general')
        self.message = Message.objects.create(channel=self.channel, user=self.user, content='Hello')
        self.client.force_login(self.user)


@override_settings(CHANNEL_LAYERS=IN_MEMORY)
class ReactionValidationTests(Fixture, PresenceTestCase):
    async def connect(self, user):
        comm = WebsocketCommunicator(application, f'ws/chat/{self.channel.id}/')
        comm.scope['user'] = user
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        await self.drain(comm)
        return comm

    async def drain(self, comm):
        out = []
        while not await comm.receive_nothing(timeout=0.05):
            out.append(json.loads(await comm.receive_from()))
        return out

    async def receive_type(self, comm, kind):
        for _ in range(20):
            data = await comm.receive_json_from(timeout=2)
            if data.get('type') == kind:
                return data
        self.fail(f'No {kind} event received')

    async def test_websocket_rejects_invalid_emoji(self):
        sender = await self.connect(self.user)
        watcher = await self.connect(self.other)
        try:
            for emoji in INVALID_EMOJIS:
                with self.subTest(emoji=repr(emoji)):
                    await sender.send_json_to({
                        'command': 'add_reaction', 'message_id': self.message.id, 'emoji': emoji,
                    })
                    error = await self.receive_type(sender, 'error')
                    self.assertEqual(error['error'], 'Invalid reaction emoji.')
            await sender.send_json_to({'command': 'add_reaction', 'message_id': self.message.id})
            self.assertEqual((await self.receive_type(sender, 'error'))['error'], 'Invalid reaction emoji.')

            self.assertEqual(await database_sync_to_async(Reaction.objects.count)(), 0)
            seen = await self.drain(watcher)
            self.assertFalse([m for m in seen if m.get('type') == 'reaction_update'], seen)
        finally:
            await aclose(sender)
            await aclose(watcher)

    async def test_websocket_accepts_and_removes_picker_emoji(self):
        sender = await self.connect(self.user)
        valid = ['👍', '❤️', '👍🏽', '1️⃣', '🇺🇸', '👨‍👩‍👧‍👦', '🏴󠁧󠁢󠁥󠁮󠁧󠁿']
        try:
            for emoji in valid:
                await sender.send_json_to({
                    'command': 'add_reaction', 'message_id': self.message.id, 'emoji': emoji,
                })
                update = await self.receive_type(sender, 'reaction_update')
                self.assertEqual((update['action'], update['emoji']), ('add', emoji))
            stored = await database_sync_to_async(
                lambda: set(Reaction.objects.values_list('emoji', flat=True))
            )()
            self.assertEqual(stored, set(valid))

            await sender.send_json_to({
                'command': 'remove_reaction', 'message_id': self.message.id, 'emoji': '👍',
            })
            update = await self.receive_type(sender, 'reaction_update')
            self.assertEqual(update['action'], 'remove')
        finally:
            await aclose(sender)

    async def test_storage_method_rejects_invalid_emoji(self):
        consumer = ChatConsumer()
        consumer.channel_id = self.channel.id
        for emoji in INVALID_EMOJIS:
            with self.subTest(emoji=repr(emoji)):
                self.assertFalse(await consumer.add_reaction(self.message.id, self.user, emoji))
        self.assertEqual(await database_sync_to_async(Reaction.objects.count)(), 0)

    def test_all_bundled_picker_emojis_are_accepted(self):
        from .reaction_validation import EMOJI_DATA
        with EMOJI_DATA.open(encoding='utf-8') as fh:
            data = json.load(fh)
        for entry in data:
            for emoji in [entry['emoji']] + [s['emoji'] for s in entry.get('skins', [])]:
                self.assertTrue(is_valid_reaction_emoji(emoji), repr(emoji))

    def test_rendered_reaction_uses_data_attribute(self):
        Reaction.objects.create(message=self.message, user=self.user, emoji='👍')
        response = self.client.get(reverse('chat_room', args=[self.channel.id]))
        self.assertEqual(response.status_code, 200)
        badges = [
            attrs for tag, attrs in elements(response.content.decode())
            if 'reaction-badge' in attrs.get('class', '').split()
        ]
        self.assertEqual(len(badges), 1)
        self.assertEqual(badges[0]['data-emoji'], '👍')
        self.assertNotIn('onclick', badges[0])


class AvatarPresetTests(Fixture, TestCase):
    def test_model_accepts_known_presets_and_empty_values(self):
        status = UserStatus.objects.create(user=self.user)
        for preset in PRESETS + [None, '']:
            with self.subTest(preset=preset):
                status.avatar_preset = preset
                status.full_clean()
                status.save()
                status.refresh_from_db()
                self.assertEqual(status.avatar_preset, preset)

    def test_model_rejects_unknown_preset(self):
        status = UserStatus.objects.create(user=self.user, avatar_preset='alien_blue')
        status.avatar_preset = '<b>x</b>'
        with self.assertRaises(ValidationError):
            status.full_clean()
        with self.assertRaises(ValidationError):
            status.save()
        status.refresh_from_db()
        self.assertEqual(status.avatar_preset, 'alien_blue')

    def test_profile_form_and_view_validate_presets(self):
        status = UserStatus.objects.create(user=self.user)
        for preset in PRESETS + ['']:
            with self.subTest(preset=preset):
                form = UserProfileForm({'avatar_preset': preset}, instance=status)
                self.assertTrue(form.is_valid(), form.errors)
                resp = self.client.post(reverse('profile_settings'), {'avatar_preset': preset})
                self.assertEqual(resp.status_code, 302)
                status.refresh_from_db()
                self.assertEqual(status.avatar_preset or '', preset)

        form = UserProfileForm({'avatar_preset': '<b>x</b>'}, instance=status)
        self.assertFalse(form.is_valid())
        self.assertIn('avatar_preset', form.errors)
        resp = self.client.post(reverse('profile_settings'), {'avatar_preset': '<b>x</b>'})
        self.assertEqual(resp.status_code, 200)
        status.refresh_from_db()
        self.assertFalse(status.avatar_preset)
        self.assertContains(self.client.get(reverse('profile_settings')), 'name="avatar_preset"')

    def test_user_info_only_returns_known_presets(self):
        status = UserStatus.objects.create(user=self.user)
        url = reverse('user_info', args=[self.user.id])
        for preset in PRESETS:
            UserStatus.objects.filter(pk=status.pk).update(avatar_preset=preset)
            self.assertEqual(
                self.client.get(url).json()['avatar_url'],
                f'/static/chat/images/avatars/{preset}.png',
            )
        for preset in ['<b>x</b>', '', None]:
            UserStatus.objects.filter(pk=status.pk).update(avatar_preset=preset)
            self.assertEqual(self.client.get(url).json()['avatar_url'], '')

    def test_migration_resets_only_invalid_presets(self):
        migration = importlib.import_module('chat.migrations.0034_reset_invalid_avatar_presets')
        values = PRESETS + [None, '', '<b>x</b>', 'unknown']
        rows = []
        for i, value in enumerate(values):
            user = User.objects.create(username=f'migration{i}')
            status = UserStatus.objects.create(user=user)
            UserStatus.objects.filter(pk=status.pk).update(avatar_preset=value)
            rows.append(status.pk)

        class Editor:
            pass
        editor = Editor()
        editor.connection = connection
        migration.reset_invalid_avatar_presets(apps, editor)

        actual = [UserStatus.objects.get(pk=pk).avatar_preset for pk in rows]
        self.assertEqual(actual, PRESETS + [None, '', None, None])


@override_settings(CHANNEL_LAYERS=IN_MEMORY)
class Release071BugTests(Fixture, TestCase):
    def test_chat_room_renders_boolean_superuser_flag(self):
        for user, expected in [(self.user, 'false'), (self.admin, 'true')]:
            self.client.force_login(user)
            resp = self.client.get(reverse('chat_room', args=[self.channel.id]))
            self.assertContains(resp, f'data-is-superuser="{expected}"')
            self.assertContains(resp, '/static/chat/page_actions.js?v=1')

        import shutil
        import subprocess
        from pathlib import Path
        from django.conf import settings
        node = shutil.which('node')
        if node:
            script = Path(settings.BASE_DIR, 'chat', 'static', 'chat', 'page_actions.js')
            harness = "const fs=require('fs'),vm=require('vm');const out=[];for(const v of ['false','true']){const cfg={dataset:{channelId:'1',currentUserId:'1',isSuperuser:v}};const document={getElementById:id=>id==='flack-chat-config'?cfg:null,addEventListener(){}};const window={};vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),{window,document});out.push([typeof window.isSuperuser,window.isSuperuser]);}console.log(JSON.stringify(out));"
            result = subprocess.run([node, '-e', harness, str(script)],
                                    check=True, capture_output=True, text=True, timeout=10)
            self.assertEqual(json.loads(result.stdout),
                             [['boolean', False], ['boolean', True]])

    def test_api_tokens_page_loads_script(self):
        resp = self.client.get(reverse('api_tokens'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        scripts = [attrs for tag, attrs in elements(html) if tag == 'script' and attrs.get('src') == '/static/chat/api_tokens.js']
        self.assertEqual(len(scripts), 1)
        self.assertIn('defer></' + 'script>', html)
        self.assertNotIn('<' + chr(92) + '/script>', html)

    def test_admin_pagination_encodes_search_query(self):
        query = 'a&b #c'
        for i in range(25):
            User.objects.create(username=f'{query}{i}')
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('custom_admin'), {'q': query, 'page': 2})
        self.assertEqual(resp.status_code, 200)
        links = [
            attrs['href'] for tag, attrs in elements(resp.content.decode())
            if tag == 'a' and attrs.get('href', '').startswith('?page=')
        ]
        self.assertEqual(len(links), 6)
        for link in links:
            self.assertIn('&q=a%26b%20%23c', link)

    def delete_and_collect(self, channel):
        layer = type('Layer', (), {})()
        layer.group_send = AsyncMock()
        self.client.force_login(self.admin)
        with patch('chat.views.get_channel_layer', return_value=layer):
            resp = self.client.post(reverse('delete_channel', args=[channel.id]))
        self.assertEqual(resp.status_code, 302)
        calls = layer.group_send.call_args_list
        for call in calls:
            self.assertEqual(call.args[1]['type'], 'channel_deleted')
        return sorted(call.args[0] for call in calls)

    def test_delete_group_channel_notifies_group_members_once(self):
        group = Group.objects.create(name='team')
        channel = Channel.objects.create(name='team-room', group=group)
        self.user.groups.add(group)
        self.other.groups.add(group)
        channel.members.add(self.user)
        User.objects.create(username='outsider')
        notified = self.delete_and_collect(channel)
        self.assertEqual(notified, sorted([f'user_{self.user.id}', f'user_{self.other.id}']))

    def test_delete_regular_channel_notifies_existing_members(self):
        self.channel.members.add(self.user)
        self.assertEqual(self.delete_and_collect(self.channel), [f'user_{self.user.id}'])
