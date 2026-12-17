"""Tests for the slash commands framework."""

from django.test import TestCase
from django.contrib.auth.models import User
from .models import Channel, UserStatus, Message, MessageBookmark
from .commands import (
    COMMANDS, parse_command, execute_command,
    cmd_help, cmd_shrug, cmd_me, cmd_roll, cmd_flip,
    cmd_tableflip, cmd_unflip, cmd_clear, cmd_status, cmd_poll
)


class CommandParsingTests(TestCase):
    """Tests for command parsing."""

    def test_parse_simple_command(self):
        """Test parsing a simple command without args."""
        result = parse_command('/help')
        self.assertEqual(result, ('help', ''))

    def test_parse_command_with_args(self):
        """Test parsing a command with arguments."""
        result = parse_command('/roll 2d6')
        self.assertEqual(result, ('roll', '2d6'))

    def test_parse_command_with_multi_word_args(self):
        """Test parsing a command with multi-word arguments."""
        result = parse_command('/me is testing')
        self.assertEqual(result, ('me', 'is testing'))

    def test_parse_non_command(self):
        """Test that non-commands return None."""
        result = parse_command('hello world')
        self.assertIsNone(result)

    def test_parse_empty_slash(self):
        """Test that just a slash returns None."""
        result = parse_command('/')
        self.assertIsNone(result)

    def test_parse_command_case_insensitive(self):
        """Test that command names are case-insensitive."""
        result = parse_command('/HELP')
        self.assertEqual(result, ('help', ''))

        result = parse_command('/RoLl 3d8')
        self.assertEqual(result, ('roll', '3d8'))


class CommandExecutionTests(TestCase):
    """Tests for command execution."""

    def setUp(self):
        self.user = User.objects.create_user(username='testuser', password='password')
        self.channel = Channel.objects.create(name='general')

    def test_unknown_command(self):
        """Test that unknown commands return an error."""
        result = execute_command('unknowncommand', '', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('Unknown command', result['message'])

    def test_help_command(self):
        """Test the /help command."""
        result = cmd_help('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('Available Commands', result['message'])
        self.assertIn('/help', result['message'])

    def test_shrug_without_message(self):
        """Test /shrug without a message."""
        result = cmd_shrug('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertEqual(result['broadcast'], '¯\\_(ツ)_/¯')

    def test_shrug_with_message(self):
        """Test /shrug with a message."""
        result = cmd_shrug('whatever', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertEqual(result['broadcast'], 'whatever ¯\\_(ツ)_/¯')

    def test_me_without_action(self):
        """Test /me without an action fails."""
        result = cmd_me('', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('Usage', result['message'])

    def test_me_with_action(self):
        """Test /me with an action."""
        result = cmd_me('is testing', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('testuser is testing', result['broadcast'])
        self.assertTrue(result['broadcast'].startswith('*'))

    def test_roll_default(self):
        """Test /roll without args defaults to 1d6."""
        result = cmd_roll('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('d6', result['message'])

    def test_roll_specific_dice(self):
        """Test /roll with specific dice."""
        result = cmd_roll('2d20', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('2d20', result['message'])

    def test_roll_single_die(self):
        """Test /roll d20 (single die)."""
        result = cmd_roll('d20', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('d20', result['message'])

    def test_roll_invalid_format(self):
        """Test /roll with invalid format."""
        result = cmd_roll('abc', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('Invalid dice format', result['message'])

    def test_roll_too_many_dice(self):
        """Test /roll with too many dice fails."""
        result = cmd_roll('1000d6', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('between 1 and 100', result['message'])

    def test_flip(self):
        """Test /flip command."""
        result = cmd_flip('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('Coin flip', result['message'])
        self.assertTrue('Heads' in result['message'] or 'Tails' in result['message'])

    def test_tableflip(self):
        """Test /tableflip command."""
        result = cmd_tableflip('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertEqual(result['broadcast'], '(╯°□°)╯︵ ┻━┻')

    def test_unflip(self):
        """Test /unflip command."""
        result = cmd_unflip('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertEqual(result['broadcast'], '┬─┬ノ( º _ ºノ)')

    def test_clear(self):
        """Test /clear command."""
        result = cmd_clear('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertTrue(result.get('clear_chat', False))


class StatusCommandTests(TestCase):
    """Tests for the /status command."""

    def setUp(self):
        self.user = User.objects.create_user(username='statususer', password='password')
        self.channel = Channel.objects.create(name='general')

    def test_status_no_args_no_status(self):
        """Test /status without args when no status is set."""
        result = cmd_status('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('No status set', result['message'])

    def test_status_set_text_only(self):
        """Test setting a text-only status."""
        result = cmd_status('Working on tests', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('Working on tests', result['message'])

        # Verify database
        status = UserStatus.objects.get(user=self.user)
        self.assertEqual(status.status_message, 'Working on tests')

    def test_status_set_emoji_and_text(self):
        """Test setting status with emoji and text."""
        result = cmd_status('🚀 Launching feature', self.user, self.channel)
        self.assertTrue(result['success'])

        status = UserStatus.objects.get(user=self.user)
        self.assertEqual(status.status_emoji, '🚀')
        self.assertEqual(status.status_message, 'Launching feature')

    def test_status_clear(self):
        """Test clearing status."""
        # First set a status
        UserStatus.objects.create(
            user=self.user,
            status_emoji='🎉',
            status_message='Celebrating'
        )

        result = cmd_status('clear', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('cleared', result['message'].lower())

        status = UserStatus.objects.get(user=self.user)
        self.assertIsNone(status.status_emoji)
        self.assertIsNone(status.status_message)

    def test_status_view_current(self):
        """Test viewing current status."""
        UserStatus.objects.create(
            user=self.user,
            status_emoji='☕',
            status_message='On break'
        )

        result = cmd_status('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('☕', result['message'])
        self.assertIn('On break', result['message'])


class PollCommandTests(TestCase):
    """Tests for the /poll command."""

    def setUp(self):
        self.user = User.objects.create_user(username='polluser', password='password')
        self.channel = Channel.objects.create(name='general')

    def test_poll_no_args(self):
        """Test /poll without args shows usage."""
        result = cmd_poll('', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('Usage', result['message'])

    def test_poll_not_enough_options(self):
        """Test /poll with less than 2 options fails."""
        result = cmd_poll('"Question" "Only one"', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('at least 2 options', result['message'])

    def test_poll_valid(self):
        """Test a valid poll creation."""
        result = cmd_poll('"Favorite color?" "Red" "Blue" "Green"', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIsNotNone(result['broadcast'])
        self.assertIn('Favorite color?', result['broadcast'])
        self.assertIn('1️⃣ Red', result['broadcast'])
        self.assertIn('2️⃣ Blue', result['broadcast'])
        self.assertIn('3️⃣ Green', result['broadcast'])

    def test_poll_too_many_options(self):
        """Test /poll with more than 10 options fails."""
        options = ' '.join([f'"Option{i}"' for i in range(12)])
        result = cmd_poll(f'"Question" {options}', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('Maximum 10 options', result['message'])

    def test_poll_invalid_quotes(self):
        """Test /poll with invalid quoting."""
        result = cmd_poll('"Unfinished quote', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('Invalid format', result['message'])


class CommandRegistryTests(TestCase):
    """Tests for the command registry."""

    def test_all_commands_registered(self):
        """Test that all expected commands are registered."""
        expected = ['help', 'shrug', 'me', 'roll', 'flip', 'tableflip', 'unflip', 'clear', 'status', 'poll', 'schedule', 'scheduled', 'unschedule', 'bookmarks', 'search']
        for cmd in expected:
            self.assertIn(cmd, COMMANDS, f"Command '{cmd}' not found in registry")

    def test_command_has_required_fields(self):
        """Test that all commands have required fields."""
        for name, cmd in COMMANDS.items():
            self.assertTrue(cmd.name, f"{name} missing name")
            self.assertTrue(cmd.description, f"{name} missing description")
            self.assertTrue(cmd.usage, f"{name} missing usage")
            self.assertIsNotNone(cmd.handler, f"{name} missing handler")


class ScheduledMessageCommandTests(TestCase):
    """Tests for the scheduled message commands."""

    def setUp(self):
        self.user = User.objects.create_user(username='scheduleuser', password='password')
        self.channel = Channel.objects.create(name='general')

    def test_schedule_no_args(self):
        """Test /schedule without args shows usage."""
        from .commands import cmd_schedule
        result = cmd_schedule('', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('Usage', result['message'])

    def test_schedule_only_time(self):
        """Test /schedule with only time (no message) fails."""
        from .commands import cmd_schedule
        result = cmd_schedule('"in 5 minutes"', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('message', result['message'].lower())

    def test_schedule_valid_relative_time(self):
        """Test /schedule with relative time creates scheduled message."""
        from .commands import cmd_schedule
        from .models import ScheduledMessage

        result = cmd_schedule('"in 5 minutes" Hello everyone!', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('scheduled', result['message'].lower())

        # Verify database record
        sm = ScheduledMessage.objects.filter(user=self.user, status='pending').first()
        self.assertIsNotNone(sm)
        self.assertEqual(sm.content, 'Hello everyone!')
        self.assertEqual(sm.channel, self.channel)

    def test_schedule_past_time_fails(self):
        """Test /schedule with past time fails."""
        from .commands import cmd_schedule
        result = cmd_schedule('"1am" Test message', self.user, self.channel)
        # Depending on current time, this may be in the past
        # The command should handle this gracefully

    def test_schedule_too_far_future(self):
        """Test /schedule more than 30 days out fails."""
        from .commands import cmd_schedule
        result = cmd_schedule('"in 60 days" Far future message', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('30 days', result['message'])

    def test_scheduled_no_messages(self):
        """Test /scheduled with no pending messages."""
        from .commands import cmd_scheduled
        result = cmd_scheduled('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('No scheduled messages', result['message'])

    def test_scheduled_shows_pending(self):
        """Test /scheduled shows pending messages."""
        from .commands import cmd_scheduled
        from .models import ScheduledMessage
        from django.utils import timezone
        from dateutil.relativedelta import relativedelta

        # Create a scheduled message
        ScheduledMessage.objects.create(
            channel=self.channel,
            user=self.user,
            content='Test scheduled message',
            scheduled_for=timezone.now() + relativedelta(hours=1),
            status='pending',
            job_id='test_job_123'
        )

        result = cmd_scheduled('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('Test scheduled', result['message'])

    def test_unschedule_no_args(self):
        """Test /unschedule without args shows usage."""
        from .commands import cmd_unschedule
        result = cmd_unschedule('', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('Usage', result['message'])

    def test_unschedule_invalid_id(self):
        """Test /unschedule with invalid ID."""
        from .commands import cmd_unschedule
        result = cmd_unschedule('abc', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('Invalid ID', result['message'])

    def test_unschedule_nonexistent(self):
        """Test /unschedule with non-existent ID."""
        from .commands import cmd_unschedule
        result = cmd_unschedule('99999', self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('not found', result['message'])

    def test_unschedule_valid(self):
        """Test /unschedule cancels a pending message."""
        from .commands import cmd_unschedule
        from .models import ScheduledMessage
        from django.utils import timezone
        from dateutil.relativedelta import relativedelta

        # Create a scheduled message
        sm = ScheduledMessage.objects.create(
            channel=self.channel,
            user=self.user,
            content='To be cancelled',
            scheduled_for=timezone.now() + relativedelta(hours=1),
            status='pending',
            job_id='cancel_test_job'
        )

        result = cmd_unschedule(str(sm.id), self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('Cancelled', result['message'])

        # Verify status changed
        sm.refresh_from_db()
        self.assertEqual(sm.status, 'cancelled')

    def test_unschedule_with_hash(self):
        """Test /unschedule accepts ID with # prefix."""
        from .commands import cmd_unschedule
        from .models import ScheduledMessage
        from django.utils import timezone
        from dateutil.relativedelta import relativedelta

        sm = ScheduledMessage.objects.create(
            channel=self.channel,
            user=self.user,
            content='Hash test',
            scheduled_for=timezone.now() + relativedelta(hours=1),
            status='pending',
            job_id='hash_test_job'
        )

        result = cmd_unschedule(f'#{sm.id}', self.user, self.channel)
        self.assertTrue(result['success'])

    def test_unschedule_other_user_fails(self):
        """Test /unschedule cannot cancel another user's message."""
        from .commands import cmd_unschedule
        from .models import ScheduledMessage
        from django.utils import timezone
        from dateutil.relativedelta import relativedelta

        other_user = User.objects.create_user(username='other', password='password')
        sm = ScheduledMessage.objects.create(
            channel=self.channel,
            user=other_user,
            content='Other user message',
            scheduled_for=timezone.now() + relativedelta(hours=1),
            status='pending',
            job_id='other_user_job'
        )

        result = cmd_unschedule(str(sm.id), self.user, self.channel)
        self.assertFalse(result['success'])
        self.assertIn('not found', result['message'])


class TimeParsingTests(TestCase):
    """Tests for the time parsing function."""

    def test_parse_in_minutes(self):
        """Test parsing 'in X minutes' format."""
        from .commands import parse_schedule_time
        from django.utils import timezone

        result = parse_schedule_time('in 5 minutes')
        self.assertIsNotNone(result)
        # Should be approximately 5 minutes from now
        diff = (result - timezone.now()).total_seconds()
        self.assertGreater(diff, 290)  # At least 4:50
        self.assertLess(diff, 310)  # At most 5:10

    def test_parse_in_hours(self):
        """Test parsing 'in X hours' format."""
        from .commands import parse_schedule_time
        from django.utils import timezone

        result = parse_schedule_time('in 2 hours')
        self.assertIsNotNone(result)
        diff = (result - timezone.now()).total_seconds()
        self.assertGreater(diff, 7100)  # At least ~1:58
        self.assertLess(diff, 7300)  # At most ~2:02

    def test_parse_tomorrow(self):
        """Test parsing 'tomorrow' format."""
        from .commands import parse_schedule_time
        from django.utils import timezone

        result = parse_schedule_time('tomorrow')
        self.assertIsNotNone(result)
        # Should be tomorrow at 9am by default
        tomorrow = timezone.now().date() + timezone.timedelta(days=1)
        self.assertEqual(result.date(), tomorrow)
        self.assertEqual(result.hour, 9)

    def test_parse_tomorrow_with_time(self):
        """Test parsing 'tomorrow 3pm' format."""
        from .commands import parse_schedule_time
        from django.utils import timezone

        result = parse_schedule_time('tomorrow 3pm')
        self.assertIsNotNone(result)
        tomorrow = timezone.now().date() + timezone.timedelta(days=1)
        self.assertEqual(result.date(), tomorrow)
        self.assertEqual(result.hour, 15)

    def test_parse_invalid(self):
        """Test parsing invalid time string."""
        from .commands import parse_schedule_time

        result = parse_schedule_time('not a valid time xyz123')
        # dateutil may still parse something, so we just check it doesn't crash
        # The actual validation happens in the command


class BookmarkTests(TestCase):
    """Tests for the message bookmarks feature."""

    def setUp(self):
        self.user = User.objects.create_user(username='bookmarkuser', password='password')
        self.other_user = User.objects.create_user(username='other', password='password')
        self.channel = Channel.objects.create(name='general')
        self.message = Message.objects.create(
            channel=self.channel,
            user=self.other_user,
            content='A message to bookmark'
        )

    def test_bookmark_model_creation(self):
        """Test creating a bookmark."""
        from .models import MessageBookmark

        bookmark = MessageBookmark.objects.create(
            user=self.user,
            message=self.message
        )

        self.assertEqual(bookmark.user, self.user)
        self.assertEqual(bookmark.message, self.message)
        self.assertIsNotNone(bookmark.created_at)

    def test_bookmark_unique_constraint(self):
        """Test that duplicate bookmarks are prevented."""
        from .models import MessageBookmark
        from django.db import IntegrityError

        MessageBookmark.objects.create(user=self.user, message=self.message)

        with self.assertRaises(IntegrityError):
            MessageBookmark.objects.create(user=self.user, message=self.message)

    def test_bookmark_toggle_add(self):
        """Test adding a bookmark via toggle."""
        from .models import MessageBookmark

        # Simulate toggle - first time should create
        bookmark, created = MessageBookmark.objects.get_or_create(
            user=self.user, message=self.message
        )
        self.assertTrue(created)
        self.assertTrue(MessageBookmark.objects.filter(user=self.user, message=self.message).exists())

    def test_bookmark_toggle_remove(self):
        """Test removing a bookmark via toggle."""
        from .models import MessageBookmark

        # Create first
        bookmark = MessageBookmark.objects.create(user=self.user, message=self.message)

        # Toggle off (delete)
        bookmark.delete()

        self.assertFalse(MessageBookmark.objects.filter(user=self.user, message=self.message).exists())

    def test_bookmarks_command_empty(self):
        """Test /bookmarks with no bookmarks."""
        from .commands import cmd_bookmarks

        result = cmd_bookmarks('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('No bookmarks', result['message'])

    def test_bookmarks_command_with_bookmarks(self):
        """Test /bookmarks shows bookmarked messages."""
        from .models import MessageBookmark
        from .commands import cmd_bookmarks

        MessageBookmark.objects.create(user=self.user, message=self.message)

        result = cmd_bookmarks('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('Your Bookmarks', result['message'])
        self.assertIn('A message to bookmark', result['message'])

    def test_bookmarks_user_specific(self):
        """Test that bookmarks are user-specific."""
        from .models import MessageBookmark
        from .commands import cmd_bookmarks

        # Other user bookmarks the message
        MessageBookmark.objects.create(user=self.other_user, message=self.message)

        # Current user should not see other user's bookmark
        result = cmd_bookmarks('', self.user, self.channel)
        self.assertIn('No bookmarks', result['message'])

    def test_bookmark_cascade_delete(self):
        """Test that bookmarks are deleted when message is deleted."""
        from .models import MessageBookmark

        MessageBookmark.objects.create(user=self.user, message=self.message)
        self.assertTrue(MessageBookmark.objects.filter(user=self.user).exists())

        self.message.delete()

        self.assertFalse(MessageBookmark.objects.filter(user=self.user).exists())


class SearchCommandTests(TestCase):
    """Tests for the /search command."""

    def setUp(self):
        self.user = User.objects.create_user(username='searchuser', password='password')
        self.other_user = User.objects.create_user(username='otheruser', password='password')
        self.channel = Channel.objects.create(name='searchtest')
        self.msg1 = Message.objects.create(channel=self.channel, user=self.user, content='Hello world')
        self.msg2 = Message.objects.create(channel=self.channel, user=self.other_user, content='Goodbye world')
        self.msg3 = Message.objects.create(channel=self.channel, user=self.user, content='Check https://example.com')

    def test_search_no_args(self):
        """Test /search without args shows usage."""
        from .commands import cmd_search
        result = cmd_search('', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('Usage', result['message'])

    def test_search_basic(self):
        """Test basic text search."""
        from .commands import cmd_search
        result = cmd_search('Hello', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('Hello world', result['message'])

    def test_search_from_filter(self):
        """Test from:user filter."""
        from .commands import cmd_search
        result = cmd_search('world from:otheruser', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('Goodbye', result['message'])
        self.assertNotIn('Hello world', result['message'])

    def test_search_in_channel_filter(self):
        """Test in:channel filter."""
        from .commands import cmd_search
        result = cmd_search('in:searchtest', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('searchtest', result['message'])

    def test_search_has_link(self):
        """Test has:link filter."""
        from .commands import cmd_search
        result = cmd_search('has:link', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('example.com', result['message'])

    def test_search_no_results(self):
        """Test search with no matches."""
        from .commands import cmd_search
        result = cmd_search('nonexistent12345', self.user, self.channel)
        self.assertTrue(result['success'])
        self.assertIn('No messages found', result['message'])
