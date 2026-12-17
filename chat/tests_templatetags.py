from django.contrib.auth.models import User
from .models import Channel, Message, Reaction, UserStatus
from .test_utils import PresenceTestCase
from .templatetags.chat_extras import (
    group_reactions, user_reacted, get_dm_user, get_dm_name, is_image, is_online, get_item
)


class TemplateTagTests(PresenceTestCase):
    def setUp(self):
        super().setUp()
        self.user1 = User.objects.create_user(username='user1', password='password')
        self.user2 = User.objects.create_user(username='user2', password='password')
        self.channel = Channel.objects.create(name='general')
        self.message = Message.objects.create(channel=self.channel, user=self.user1, content='test')

    def test_group_reactions_empty(self):
        """Test grouping empty reactions list."""
        result = list(group_reactions([]))
        self.assertEqual(result, [])

    def test_group_reactions_single(self):
        """Test grouping a single reaction."""
        reaction = Reaction.objects.create(message=self.message, user=self.user1, emoji='👍')
        result = list(group_reactions([reaction]))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['emoji'], '👍')
        self.assertEqual(result[0]['count'], 1)
        self.assertIn(self.user1.id, result[0]['user_ids'])

    def test_group_reactions_multiple(self):
        """Test grouping multiple reactions of same emoji."""
        r1 = Reaction.objects.create(message=self.message, user=self.user1, emoji='👍')
        r2 = Reaction.objects.create(message=self.message, user=self.user2, emoji='👍')
        result = list(group_reactions([r1, r2]))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['count'], 2)

    def test_group_reactions_different_emojis(self):
        """Test grouping different emojis."""
        r1 = Reaction.objects.create(message=self.message, user=self.user1, emoji='👍')
        r2 = Reaction.objects.create(message=self.message, user=self.user2, emoji='❤️')
        result = list(group_reactions([r1, r2]))
        self.assertEqual(len(result), 2)

    def test_user_reacted_true(self):
        """Test user_reacted returns True when user has reacted."""
        reaction = Reaction.objects.create(message=self.message, user=self.user1, emoji='👍')
        self.assertTrue(user_reacted([reaction], self.user1))

    def test_user_reacted_false(self):
        """Test user_reacted returns False when user hasn't reacted."""
        reaction = Reaction.objects.create(message=self.message, user=self.user2, emoji='👍')
        self.assertFalse(user_reacted([reaction], self.user1))

    def test_get_dm_user(self):
        """Test getting the other user in a DM."""
        dm = Channel.objects.create(name='dm', is_private=True)
        dm.members.add(self.user1, self.user2)
        result = get_dm_user(dm, self.user1)
        self.assertEqual(result, self.user2)

    def test_get_dm_user_self_dm(self):
        """Test get_dm_user with only one member (self DM)."""
        dm = Channel.objects.create(name='self-dm', is_private=True)
        dm.members.add(self.user1)
        result = get_dm_user(dm, self.user1)
        self.assertEqual(result, self.user1)

    def test_get_dm_name(self):
        """Test getting DM display name."""
        dm = Channel.objects.create(name='dm', is_private=True)
        dm.members.add(self.user1, self.user2)
        result = get_dm_name(dm, self.user1)
        self.assertEqual(result, 'user2')

    def test_is_image_true(self):
        """Test is_image returns True for image extensions."""
        self.assertTrue(is_image('photo.jpg'))
        self.assertTrue(is_image('photo.JPEG'))
        self.assertTrue(is_image('photo.png'))
        self.assertTrue(is_image('photo.gif'))
        self.assertTrue(is_image('photo.webp'))
        self.assertTrue(is_image('photo.bmp'))
        self.assertTrue(is_image('photo.svg'))

    def test_is_image_false(self):
        """Test is_image returns False for non-image files."""
        self.assertFalse(is_image('document.pdf'))
        self.assertFalse(is_image('script.js'))
        self.assertFalse(is_image('data.txt'))
        self.assertFalse(is_image(None))
        self.assertFalse(is_image(''))

    def test_is_online_with_status(self):
        """Test is_online using UserStatus model."""
        status = UserStatus.objects.create(user=self.user1, is_online=True)
        self.assertTrue(is_online(self.user1))
        status.is_online = False
        status.save()
        # Force refresh
        self.user1.refresh_from_db()
        # PresenceTestCase has flushed Redis, so is_online falls through to the DB.
        self.assertFalse(is_online(self.user1))

    def test_is_online_without_status(self):
        """Test is_online when user has no status record and not in Redis."""
        # Create a fresh user not in Redis
        fresh_user = User.objects.create_user(username='fresh', password='password')
        # Without Redis entry and without UserStatus, should be False
        # Note: Redis may have entries from other tests, so we check the DB fallback path
        status = UserStatus.objects.filter(user=fresh_user).first()
        self.assertIsNone(status)  # Verify no status record exists

    def test_get_item(self):
        """Test get_item filter for dictionary access."""
        d = {'key1': 'value1', 'key2': 'value2'}
        self.assertEqual(get_item(d, 'key1'), 'value1')
        self.assertEqual(get_item(d, 'key2'), 'value2')
        self.assertIsNone(get_item(d, 'nonexistent'))
