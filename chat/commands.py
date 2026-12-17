"""
Slash Commands Framework for Flack

Provides a registry and handlers for /command messages in chat.
"""
import re
import random
from dataclasses import dataclass
from typing import Callable, Optional, Dict, Any, Tuple


@dataclass
class SlashCommand:
    """Represents a registered slash command."""
    name: str
    handler: Callable
    description: str
    usage: str
    ephemeral: bool = True  # Only visible to sender by default


# Global command registry
COMMANDS: Dict[str, SlashCommand] = {}


def register_command(name: str, description: str, usage: str, ephemeral: bool = True):
    """Decorator to register a slash command handler."""
    def decorator(handler: Callable):
        COMMANDS[name.lower()] = SlashCommand(
            name=name,
            handler=handler,
            description=description,
            usage=usage,
            ephemeral=ephemeral
        )
        return handler
    return decorator


def parse_command(message: str) -> Optional[Tuple[str, str]]:
    """
    Parse a slash command from a message.

    Returns (command_name, args_string) or None if not a valid command.
    """
    if not message.startswith('/'):
        return None

    # Split on first space to get command and args
    parts = message[1:].split(None, 1)  # Remove leading /
    if not parts:
        return None

    command_name = parts[0].lower()
    args = parts[1] if len(parts) > 1 else ''

    return (command_name, args)


def execute_command(command_name: str, args: str, user, channel) -> Dict[str, Any]:
    """
    Execute a slash command and return the response.

    Returns dict with:
        - type: 'command_response'
        - command: the command that was run
        - success: bool
        - message: response message to display
        - ephemeral: bool (only visible to sender)
        - broadcast: optional message to broadcast to channel
    """
    if command_name not in COMMANDS:
        return {
            'type': 'command_response',
            'command': f'/{command_name}',
            'success': False,
            'message': f'Unknown command: /{command_name}. Type /help for available commands.',
            'ephemeral': True,
            'broadcast': None
        }

    cmd = COMMANDS[command_name]
    try:
        result = cmd.handler(args, user, channel)
        result['type'] = 'command_response'
        result['command'] = f'/{command_name}'
        if 'ephemeral' not in result:
            result['ephemeral'] = cmd.ephemeral
        if 'broadcast' not in result:
            result['broadcast'] = None
        return result
    except Exception as e:
        return {
            'type': 'command_response',
            'command': f'/{command_name}',
            'success': False,
            'message': f'Error executing /{command_name}: {str(e)}',
            'ephemeral': True,
            'broadcast': None
        }


# ============================================================================
# Built-in Commands
# ============================================================================


def _format_for_user(value, user, fmt):
    """Format a datetime for slash-command text in the user's profile timezone.

    Slash-command replies are plain text, so the browser can't localize them.
    Uses the timezone chosen in Profile settings; when none is set ("Server
    default") the time is shown in UTC and labeled as such.
    """
    from .templatetags.chat_extras import _utc
    from .models import UserStatus
    tz_name = ''
    try:
        tz_name = UserStatus.objects.filter(user=user).values_list('timezone', flat=True).first() or ''
    except Exception:
        tz_name = ''
    if tz_name:
        try:
            from zoneinfo import ZoneInfo
            local = _utc(value).astimezone(ZoneInfo(tz_name))
            label = ''
        except Exception:
            local, label = _utc(value), ' UTC'
    else:
        local, label = _utc(value), ' UTC'
    if fmt == 'schedule':
        return local.strftime('%I:%M %p on %b %d').lstrip('0') + label
    if fmt == 'scheduled_list':
        return local.strftime('%I:%M %p, %b %d').lstrip('0') + label
    if fmt == 'day':
        return local.strftime('%b %d')
    return local.strftime('%b %d, ') + local.strftime('%I:%M %p').lstrip('0') + label


@register_command('help', 'Show available commands', '/help')
def cmd_help(args: str, user, channel) -> Dict[str, Any]:
    """Display list of available commands."""
    lines = ['**Available Commands:**', '']
    for name, cmd in sorted(COMMANDS.items()):
        lines.append(f'`{cmd.usage}` - {cmd.description}')

    return {
        'success': True,
        'message': '\n'.join(lines)
    }


@register_command('shrug', 'Append ¯\\_(ツ)_/¯ to your message', '/shrug [message]', ephemeral=False)
def cmd_shrug(args: str, user, channel) -> Dict[str, Any]:
    """Send a message with shrug appended."""
    shrug = '¯\\_(ツ)_/¯'
    message = f'{args} {shrug}' if args else shrug

    return {
        'success': True,
        'message': f'Sending: {message}',
        'ephemeral': True,
        'broadcast': message  # This gets sent as a regular message
    }


@register_command('me', 'Send an action message', '/me [action]', ephemeral=False)
def cmd_me(args: str, user, channel) -> Dict[str, Any]:
    """Send an italicized action message."""
    if not args:
        return {
            'success': False,
            'message': 'Usage: /me [action]. Example: /me is typing...'
        }

    # Action messages are italicized
    message = f'*{user.username} {args}*'

    return {
        'success': True,
        'message': f'Action sent',
        'ephemeral': True,
        'broadcast': message
    }


@register_command('roll', 'Roll dice', '/roll [dice] (e.g., /roll 2d6)')
def cmd_roll(args: str, user, channel) -> Dict[str, Any]:
    """Roll dice in NdM format."""
    args = args.strip() or '1d6'  # Default to 1d6

    # Parse dice notation: NdM (N dice with M sides)
    match = re.match(r'^(\d+)?d(\d+)$', args.lower())
    if not match:
        return {
            'success': False,
            'message': 'Invalid dice format. Use NdM (e.g., 2d6, d20, 3d8)'
        }

    num_dice = int(match.group(1) or 1)
    num_sides = int(match.group(2))

    if num_dice < 1 or num_dice > 100:
        return {
            'success': False,
            'message': 'Number of dice must be between 1 and 100'
        }

    if num_sides < 2 or num_sides > 1000:
        return {
            'success': False,
            'message': 'Number of sides must be between 2 and 1000'
        }

    rolls = [random.randint(1, num_sides) for _ in range(num_dice)]
    total = sum(rolls)

    if num_dice == 1:
        message = f'🎲 Rolled d{num_sides}: **{total}**'
    else:
        rolls_str = ' + '.join(str(r) for r in rolls)
        message = f'🎲 Rolled {num_dice}d{num_sides}: {rolls_str} = **{total}**'

    return {
        'success': True,
        'message': message
    }


@register_command('flip', 'Flip a coin', '/flip')
def cmd_flip(args: str, user, channel) -> Dict[str, Any]:
    """Flip a coin."""
    result = random.choice(['Heads', 'Tails'])
    emoji = '🪙'

    return {
        'success': True,
        'message': f'{emoji} Coin flip: **{result}**'
    }


@register_command('tableflip', 'Flip a table', '/tableflip', ephemeral=False)
def cmd_tableflip(args: str, user, channel) -> Dict[str, Any]:
    """Send table flip emoticon."""
    message = '(╯°□°)╯︵ ┻━┻'

    return {
        'success': True,
        'message': 'Table flipped!',
        'ephemeral': True,
        'broadcast': message
    }


@register_command('unflip', 'Put the table back', '/unflip', ephemeral=False)
def cmd_unflip(args: str, user, channel) -> Dict[str, Any]:
    """Send table unflip emoticon."""
    message = '┬─┬ノ( º _ ºノ)'

    return {
        'success': True,
        'message': 'Table restored.',
        'ephemeral': True,
        'broadcast': message
    }


@register_command('clear', 'Clear your chat view (client-side only)', '/clear')
def cmd_clear(args: str, user, channel) -> Dict[str, Any]:
    """Clear the chat view. This is handled client-side."""
    return {
        'success': True,
        'message': '__CLEAR_CHAT__',  # Special marker for client-side handling
        'clear_chat': True
    }


@register_command('status', 'Set your status message', '/status [emoji] [message]')
def cmd_status(args: str, user, channel) -> Dict[str, Any]:
    """Set user's status emoji and message."""
    from .models import UserStatus

    args = args.strip()

    if not args:
        # Show current status
        try:
            status = UserStatus.objects.get(user=user)
            emoji = status.status_emoji or ''
            msg = status.status_message or ''
            if emoji or msg:
                return {
                    'success': True,
                    'message': f'Your current status: {emoji} {msg}'.strip()
                }
            else:
                return {
                    'success': True,
                    'message': 'No status set. Use `/status [emoji] [message]` to set one.'
                }
        except UserStatus.DoesNotExist:
            return {
                'success': True,
                'message': 'No status set. Use `/status [emoji] [message]` to set one.'
            }

    # Parse emoji and message
    # Check if first "word" is an emoji (simple check: starts with non-ASCII or common emoji chars)
    parts = args.split(None, 1)
    first_part = parts[0]

    # Simple emoji detection: if first char is not ASCII letter/number, treat as emoji
    status_emoji = None
    status_message = args

    if first_part and (not first_part[0].isascii() or ord(first_part[0]) > 127):
        status_emoji = first_part
        status_message = parts[1] if len(parts) > 1 else ''
    elif first_part.startswith(':') and first_part.endswith(':'):
        # Slack-style :emoji: notation
        status_emoji = first_part
        status_message = parts[1] if len(parts) > 1 else ''

    # Handle "clear" to remove status
    if args.lower() == 'clear':
        status_obj, _ = UserStatus.objects.get_or_create(user=user)
        status_obj.status_emoji = None
        status_obj.status_message = None
        status_obj.save()
        return {
            'success': True,
            'message': 'Status cleared.'
        }

    # Update status
    status_obj, _ = UserStatus.objects.get_or_create(user=user)
    status_obj.status_emoji = status_emoji
    status_obj.status_message = status_message[:100] if status_message else None
    status_obj.save()

    display = f'{status_emoji} {status_message}'.strip() if status_emoji else status_message
    return {
        'success': True,
        'message': f'Status updated: {display}'
    }


@register_command('poll', 'Create a poll', '/poll "Question" "Option1" "Option2" ...', ephemeral=False)
def cmd_poll(args: str, user, channel) -> Dict[str, Any]:
    """Create a poll with reaction-based voting."""
    import shlex

    if not args.strip():
        return {
            'success': False,
            'message': 'Usage: `/poll "Question" "Option1" "Option2" ...`\nExample: `/poll "What for lunch?" "Pizza" "Tacos" "Salad"`'
        }

    # Parse quoted strings
    try:
        parts = shlex.split(args)
    except ValueError as e:
        return {
            'success': False,
            'message': f'Invalid format: {e}. Use quotes around each option.'
        }

    if len(parts) < 3:
        return {
            'success': False,
            'message': 'Polls need a question and at least 2 options.\nUsage: `/poll "Question" "Option1" "Option2"`'
        }

    if len(parts) > 11:  # 1 question + 10 options max
        return {
            'success': False,
            'message': 'Maximum 10 options allowed.'
        }

    question = parts[0]
    options = parts[1:]

    # Number emojis for voting
    number_emojis = ['1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣', '7️⃣', '8️⃣', '9️⃣', '🔟']

    # Build poll message
    poll_lines = [f'📊 **Poll: {question}**', '']
    for i, option in enumerate(options):
        poll_lines.append(f'{number_emojis[i]} {option}')

    poll_lines.append('')
    poll_lines.append('*React with the number to vote!*')

    poll_message = '\n'.join(poll_lines)

    return {
        'success': True,
        'message': 'Poll created!',
        'ephemeral': True,
        'broadcast': poll_message
    }


# ============================================================================
# Scheduled Message Commands
# ============================================================================

def parse_schedule_time(time_str: str):
    """
    Parse a time string into a datetime object.
    Supports formats like:
    - "in 5 minutes", "in 1 hour"
    - "3pm", "3:30pm", "15:00"
    - "tomorrow", "tomorrow 9am"
    - "2025-01-10 14:30" (ISO format)
    """
    from dateutil import parser as date_parser
    from dateutil.relativedelta import relativedelta
    from django.utils import timezone
    import re

    time_str = time_str.strip().lower()
    now = timezone.now()

    # Handle "in X minutes/hours/days"
    in_match = re.match(r'^in\s+(\d+)\s+(minute|minutes|min|hour|hours|hr|day|days)$', time_str)
    if in_match:
        amount = int(in_match.group(1))
        unit = in_match.group(2)
        if unit in ('minute', 'minutes', 'min'):
            return now + relativedelta(minutes=amount)
        elif unit in ('hour', 'hours', 'hr'):
            return now + relativedelta(hours=amount)
        elif unit in ('day', 'days'):
            return now + relativedelta(days=amount)

    # Handle "tomorrow" with optional time
    if time_str.startswith('tomorrow'):
        tomorrow = now + relativedelta(days=1)
        time_part = time_str.replace('tomorrow', '').strip()
        if time_part:
            try:
                parsed_time = date_parser.parse(time_part)
                return tomorrow.replace(
                    hour=parsed_time.hour,
                    minute=parsed_time.minute,
                    second=0,
                    microsecond=0
                )
            except Exception:
                pass
        return tomorrow.replace(hour=9, minute=0, second=0, microsecond=0)

    # Try dateutil parser for everything else
    try:
        parsed = date_parser.parse(time_str, fuzzy=True)
        # Make timezone-aware if needed (before comparison)
        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed)
        # If no date specified and time is in the past, assume tomorrow
        if parsed.date() == now.date() and parsed <= now:
            parsed = parsed + relativedelta(days=1)
        return parsed
    except Exception:
        return None


@register_command('schedule', 'Schedule a message for later', '/schedule [time] [message]')
def cmd_schedule(args: str, user, channel) -> Dict[str, Any]:
    """Schedule a message to be sent at a future time."""
    import shlex
    import uuid
    from django.utils import timezone

    if not args.strip():
        return {
            'success': False,
            'message': (
                'Usage: `/schedule [time] [message]`\n\n'
                '**Examples:**\n'
                '• `/schedule "in 5 minutes" Hello everyone!`\n'
                '• `/schedule "3pm" Meeting time!`\n'
                '• `/schedule "tomorrow 9am" Good morning!`\n'
                '• `/schedule "2025-01-10 14:30" Don\'t forget!`'
            )
        }

    # Parse: first quoted string or word is time, rest is message
    try:
        parts = shlex.split(args)
    except ValueError:
        # Fallback: split on first space after closing quote
        if args.startswith('"'):
            end_quote = args.find('"', 1)
            if end_quote > 0:
                time_str = args[1:end_quote]
                message = args[end_quote + 1:].strip()
            else:
                return {'success': False, 'message': 'Invalid format. Use quotes around the time.'}
        else:
            parts = args.split(None, 1)
            time_str = parts[0]
            message = parts[1] if len(parts) > 1 else ''

    if len(parts) >= 2:
        time_str = parts[0]
        message = ' '.join(parts[1:])
    elif len(parts) == 1:
        return {'success': False, 'message': 'Please provide both a time and a message.'}

    if not message:
        return {'success': False, 'message': 'Please provide a message to schedule.'}

    # Parse the time
    scheduled_time = parse_schedule_time(time_str)
    if not scheduled_time:
        return {
            'success': False,
            'message': f'Could not parse time: "{time_str}"\nTry formats like: "in 5 minutes", "3pm", "tomorrow 9am"'
        }

    # Ensure it's in the future
    now = timezone.now()
    if scheduled_time <= now:
        return {
            'success': False,
            'message': 'Scheduled time must be in the future.'
        }

    # Don't allow scheduling more than 30 days out
    from dateutil.relativedelta import relativedelta
    max_future = now + relativedelta(days=30)
    if scheduled_time > max_future:
        return {
            'success': False,
            'message': 'Cannot schedule messages more than 30 days in advance.'
        }

    # Create the scheduled message record
    from .models import ScheduledMessage
    from .scheduler import get_scheduler, send_scheduled_message

    job_id = f'scheduled_msg_{uuid.uuid4().hex[:8]}'

    sm = ScheduledMessage.objects.create(
        channel=channel,
        user=user,
        content=message,
        scheduled_for=scheduled_time,
        job_id=job_id
    )

    # Schedule the job with APScheduler
    scheduler = get_scheduler()
    scheduler.add_job(
        send_scheduled_message,
        'date',
        run_date=scheduled_time,
        args=[sm.id],
        id=job_id,
        replace_existing=True
    )

    # Format the time for display
    time_display = _format_for_user(scheduled_time, user, 'schedule')

    return {
        'success': True,
        'message': f'Message scheduled for **{time_display}** (ID: #{sm.id})\n\nPreview: "{message[:50]}{"..." if len(message) > 50 else ""}"'
    }


@register_command('scheduled', 'View your scheduled messages', '/scheduled')
def cmd_scheduled(args: str, user, channel) -> Dict[str, Any]:
    """List pending scheduled messages for the user."""
    from .models import ScheduledMessage
    from django.utils import timezone

    pending = ScheduledMessage.objects.filter(
        user=user,
        status='pending'
    ).order_by('scheduled_for')[:10]

    if not pending:
        return {
            'success': True,
            'message': 'No scheduled messages.\n\nUse `/schedule [time] [message]` to schedule one.'
        }

    now = timezone.now()
    lines = ['**Your Scheduled Messages:**', '']

    for sm in pending:
        time_str = _format_for_user(sm.scheduled_for, user, 'scheduled_list')
        preview = sm.content[:30] + '...' if len(sm.content) > 30 else sm.content

        # Calculate time remaining
        delta = sm.scheduled_for - now
        if delta.days > 0:
            remaining = f'in {delta.days}d'
        elif delta.seconds >= 3600:
            remaining = f'in {delta.seconds // 3600}h'
        else:
            remaining = f'in {delta.seconds // 60}m'

        lines.append(f'`#{sm.id}` **{time_str}** ({remaining}) → #{sm.channel.name}')
        lines.append(f'   "{preview}"')
        lines.append('')

    lines.append('Use `/unschedule [id]` to cancel.')

    return {'success': True, 'message': '\n'.join(lines)}


@register_command('unschedule', 'Cancel a scheduled message', '/unschedule [id]')
def cmd_unschedule(args: str, user, channel) -> Dict[str, Any]:
    """Cancel a pending scheduled message by ID."""
    from .models import ScheduledMessage
    from .scheduler import get_scheduler

    args = args.strip()

    # Handle # prefix
    if args.startswith('#'):
        args = args[1:]

    if not args:
        return {
            'success': False,
            'message': 'Usage: `/unschedule [id]`\n\nUse `/scheduled` to see your scheduled messages.'
        }

    try:
        msg_id = int(args)
    except ValueError:
        return {'success': False, 'message': f'Invalid ID: "{args}". Use a number.'}

    try:
        sm = ScheduledMessage.objects.get(id=msg_id, user=user, status='pending')
    except ScheduledMessage.DoesNotExist:
        return {
            'success': False,
            'message': f'Scheduled message #{msg_id} not found or already sent/cancelled.'
        }

    # Remove the scheduler job
    if sm.job_id:
        try:
            scheduler = get_scheduler()
            scheduler.remove_job(sm.job_id)
        except Exception:
            pass  # Job may have already executed or been removed

    sm.status = 'cancelled'
    sm.save()

    preview = sm.content[:30] + '...' if len(sm.content) > 30 else sm.content
    return {
        'success': True,
        'message': f'Cancelled scheduled message #{msg_id}.\n\n~~"{preview}"~~'
    }


# ============================================================================
# Bookmark Commands
# ============================================================================

@register_command('bookmarks', 'View your bookmarked messages', '/bookmarks')
def cmd_bookmarks(args: str, user, channel) -> Dict[str, Any]:
    """Show user's bookmarked messages."""
    from .models import MessageBookmark

    bookmarks = MessageBookmark.objects.filter(
        user=user
    ).select_related('message__channel', 'message__user').order_by('-created_at')[:10]

    if not bookmarks:
        return {
            'success': True,
            'message': 'No bookmarks yet.\n\nClick 🔖 on any message to save it for later.'
        }

    lines = ['**Your Bookmarks:**', '']

    for bm in bookmarks:
        preview = bm.message.content[:40] + '...' if len(bm.message.content) > 40 else bm.message.content
        time_str = _format_for_user(bm.created_at, user, 'day')
        lines.append(f'• **#{bm.message.channel.name}** - {bm.message.user.username} ({time_str})')
        lines.append(f'  "{preview}"')
        lines.append('')

    if len(bookmarks) == 10:
        lines.append('_Showing 10 most recent bookmarks._')

    return {'success': True, 'message': '\n'.join(lines)}


# ============================================================================
# Search Commands
# ============================================================================

@register_command('search', 'Search messages', '/search <query> [from:user] [in:channel] [after:YYYY-MM-DD] [has:link|file]')
def cmd_search(args: str, user, channel) -> Dict[str, Any]:
    """Search messages across accessible channels."""
    from .search import search_messages

    if not args.strip():
        return {
            'success': True,
            'message': '**Message Search**\n\n'
                      'Usage: `/search <query>`\n\n'
                      '**Filters:**\n'
                      '- `from:username` - Messages from a user\n'
                      '- `in:channel` - Messages in a channel\n'
                      '- `after:YYYY-MM-DD` - Messages after date\n'
                      '- `has:link` - Messages with URLs\n'
                      '- `has:file` - Messages with attachments\n\n'
                      'Example: `/search hello from:alice in:general`'
        }

    # Shared search logic (same filters as the HTTP search view).
    qs = search_messages(user, args)
    results = list(qs.select_related('channel', 'user').order_by('-timestamp')[:10])

    if not results:
        return {'success': True, 'message': f'No messages found for "{args.strip()}"'}

    # Format results
    lines = [f'**Search Results** ({len(results)} found):', '']
    for msg in results:
        preview = msg.content[:50] + '...' if len(msg.content) > 50 else msg.content
        time_str = _format_for_user(msg.timestamp, user, 'search')
        channel_name = msg.channel.name if not msg.channel.is_private else 'DM'
        lines.append(f'**#{channel_name}** - {msg.user.username} ({time_str})')
        lines.append(f'> {preview}')
        lines.append('')

    if len(results) == 10:
        lines.append('_Showing first 10 results. Use filters to narrow search._')

    return {'success': True, 'message': '\n'.join(lines)}
