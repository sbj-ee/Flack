import json
import logging
from channels.generic.websocket import AsyncWebsocketConsumer
from .templatetags.chat_extras import iso_utc
from .models import Message, Channel, Reaction, LinkPreview, ChannelReadState, ChannelMute
from django.utils import timezone
from .activity import activity_event, GLOBAL_GROUP
from django.contrib.auth.models import User
from channels.db import database_sync_to_async
import asyncio
import time
from .utils import extract_urls, fetch_opengraph_data
from . import commands
from . import limits
from .reaction_validation import is_valid_reaction_emoji

import redis.asyncio as aioredis
from django.conf import settings

logger = logging.getLogger(__name__)

# Async Redis connection (lazily initialized)
_redis_pool = None
_redis_retry_at = 0.0
REDIS_RETRY_COOLDOWN = 30  # seconds

async def get_redis():
    """Get or create async Redis connection, retrying after a failure cooldown."""
    global _redis_pool, _redis_retry_at
    if _redis_pool is None or (_redis_pool is False and time.monotonic() >= _redis_retry_at):
        client = None
        try:
            from .redis_config import redis_params
            client = aioredis.Redis(**redis_params())
            _redis_pool = client
            await client.ping()
        except Exception as e:
            logger.warning(
                "Redis not connected; presence features disabled, retrying in %ss. Error: %s",
                REDIS_RETRY_COOLDOWN, e,
            )
            _redis_pool = False
            _redis_retry_at = time.monotonic() + REDIS_RETRY_COOLDOWN
            if client is not None:
                try:
                    await client.aclose()
                except Exception:
                    pass
    return _redis_pool if _redis_pool else None

# A connection whose liveness timestamp hasn't been refreshed within this many
# seconds is considered dead and reaped (see chat/scheduler.py). Clients send a
# heartbeat well inside this window.
PRESENCE_TTL_SECONDS = 150


class BasePresenceConsumer(AsyncWebsocketConsumer):
    async def update_user_status(self, user_id, status):
        # Update Redis Connection Set
        is_now_online = False
        is_now_offline = False

        r = await get_redis()
        if r:
            try:
                conn_key = f'user_conns_{user_id}'
                if status == 'online':
                    # Add this specific connection + record its liveness so the
                    # reaper can expire it if heartbeats stop (unclean drop).
                    await r.sadd(conn_key, self.channel_name)
                    await r.zadd('conn_alive', {self.channel_name: time.time()})
                    await r.hset('conn_user', self.channel_name, user_id)
                    # Mark as online
                    await r.sadd('online_users', user_id)
                    is_now_online = True
                else:
                    # Remove this specific connection
                    await r.srem(conn_key, self.channel_name)
                    await r.zrem('conn_alive', self.channel_name)
                    await r.hdel('conn_user', self.channel_name)
                    # Check if any connections remain
                    if await r.scard(conn_key) == 0:
                        await r.srem('online_users', user_id)
                        is_now_offline = True
            except Exception:
                pass
        else:
            if status == 'online':
                is_now_online = True
            else:
                is_now_offline = True

        if is_now_online:
            await self.set_user_presence(user_id, True)
            await self.channel_layer.group_send(
                "global_presence",
                {
                    'type': 'user_status',
                    'user_id': user_id,
                    'status': 'online'
                }
            )
        
        if is_now_offline:
            await self.set_user_presence(user_id, False)
            await self.channel_layer.group_send(
                "global_presence",
                {
                    'type': 'user_status',
                    'user_id': user_id,
                    'status': 'offline'
                }
            )

    async def refresh_heartbeat(self):
        """Refresh this connection's liveness timestamp on each client heartbeat.

        Also re-asserts presence if the reaper had marked the user offline during
        a transient stall, so a still-connected client recovers automatically.
        """
        if not getattr(self, 'user', None) or not self.user.is_authenticated:
            return
        r = await get_redis()
        if not r:
            return
        try:
            await r.zadd('conn_alive', {self.channel_name: time.time()})
            await r.hset('conn_user', self.channel_name, self.user.id)
            await r.sadd(f'user_conns_{self.user.id}', self.channel_name)
            if not await r.sismember('online_users', self.user.id):
                await self.update_user_status(self.user.id, 'online')
        except Exception:
            pass

    async def send_presence_snapshot(self):
        """Send the set of currently-online user ids to this socket.

        Sent in reply to the client's 'presence_sync' command, which clients
        send right after a socket opens, so a client that reconnects
        after a drop (e.g. flack-web restarting) immediately re-syncs every
        presence dot instead of waiting for the next status change.
        """
        r = await get_redis()
        if not r:
            return
        try:
            members = await r.smembers('online_users')
        except Exception:
            return
        ids = []
        for m in members or []:
            try:
                ids.append(int(m))
            except (TypeError, ValueError):
                continue
        try:
            await self.send(text_data=json.dumps({
                'type': 'presence_snapshot',
                'online_user_ids': sorted(ids),
            }))
        except Exception:
            pass

    @database_sync_to_async
    def set_user_presence(self, user_id, is_online):
        from .models import UserStatus
        UserStatus.objects.update_or_create(
            user_id=user_id,
            defaults={'is_online': is_online}
        )

    async def user_status(self, event):
        await self.send(text_data=json.dumps({
            'type': 'user_status',
            'user_id': event['user_id'],
            'status': event['status']
        }))

    async def channel_activity(self, event):
        """Tell this socket's user that a channel they can see has a new message.

        Sent only when the user is not the sender, can access the channel
        (permissions.user_can_access_channel) and has not muted it. The client
        payload carries only the channel id.
        """
        channel_id = event.get('channel_id')
        if event.get('sender_id') == self.user.id:
            return
        if not await self.should_receive_activity(channel_id):
            return
        await self.send(text_data=json.dumps({
            'type': 'channel_activity',
            'channel_id': channel_id,
        }))

    @database_sync_to_async
    def should_receive_activity(self, channel_id):
        from .permissions import user_can_access_channel
        try:
            channel = Channel.objects.get(id=channel_id)
        except (Channel.DoesNotExist, ValueError, TypeError):
            return False
        if not user_can_access_channel(self.user, channel):
            return False
        return not ChannelMute.objects.filter(user=self.user, channel_id=channel.id).exists()


class GlobalPresenceConsumer(BasePresenceConsumer):
    async def connect(self):
        self.user = self.scope['user']
        if not self.user.is_authenticated:
            await self.close()
            return

        # Subscribe to global updates
        await self.channel_layer.group_add("global_presence", self.channel_name)
        # Subscribe to personal notifications
        await self.channel_layer.group_add(f"user_{self.user.id}", self.channel_name)

        await self.accept()
        await self.update_user_status(self.user.id, 'online')

    async def disconnect(self, close_code):
        if self.user.is_authenticated:
            await self.channel_layer.group_discard("global_presence", self.channel_name)
            await self.channel_layer.group_discard(f"user_{self.user.id}", self.channel_name)
            await self.update_user_status(self.user.id, 'offline')

    async def receive(self, text_data):
        try:
            data = json.loads(text_data)
        except (ValueError, TypeError):
            return
        if not isinstance(data, dict):
            return
        if data.get('command') == 'heartbeat':
            await self.refresh_heartbeat()
        elif data.get('command') == 'presence_sync':
            # Client asks for the current online set right after (re)connect.
            await self.send_presence_snapshot()

    async def notification(self, event):
        await self.send(text_data=json.dumps({
            'type': 'notification',
            'channel_id': event.get('channel_id', 0),
            'message_id': event.get('message_id', 0),
            'sender': event.get('sender', ''),
            'content': event.get('content', ''),
            'channel_name': event.get('channel_name'),
            'kind': event.get('kind'),
            'is_dm': event.get('is_dm', False),
            'title': event.get('title'),
            'body': event.get('body'),
            'link': event.get('link'),
        }))

    async def channel_deleted(self, event):
        await self.send(text_data=json.dumps({
            'type': 'channel_deleted',
            'channel_id': event['channel_id'],
            'channel_name': event.get('channel_name'),
            'deleted_by': event.get('deleted_by')
        }))

    async def channel_created(self, event):
        await self.send(text_data=json.dumps({
            'type': 'channel_created',
            'channel_id': event['channel_id'],
            'channel_name': event.get('channel_name'),
            'created_by': event.get('created_by'),
            'created_by_id': event.get('created_by_id'),
            'is_dm': event.get('is_dm', False)
        }))


def _message_id(value):
    """Coerce a client-supplied message id to int, or None if invalid."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


class ChatConsumer(BasePresenceConsumer):
    async def connect(self):
        self.user = self.scope['user']
        if not self.user.is_authenticated:
            await self.close()
            return

        self.channel_id = self.scope['url_route']['kwargs']['channel_id']

        # Authorization: only join if the user may access this channel.
        # The HTTP chat_room view enforces this; the socket must too,
        # otherwise any authenticated user could read/post in private,
        # group-restricted, or DM channels by guessing the channel id.
        if not await self.user_can_access_channel():
            await self.close()
            return

        self.room_group_name = f'chat_{self.channel_id}'

        await self.channel_layer.group_add(
            self.room_group_name,
            self.channel_name
        )
        # Add to personal notification group
        await self.channel_layer.group_add(
            f"user_{self.user.id}",
            self.channel_name
        )
        # Subscribe to global presence updates
        await self.channel_layer.group_add(
            "global_presence",
            self.channel_name
        )

        await self.accept()

        # Mark user as online
        await self.update_user_status(self.user.id, 'online')

    async def disconnect(self, close_code):
        # Skip cleanup if connection was rejected (unauthenticated)
        if not hasattr(self, 'room_group_name'):
            return

        await self.channel_layer.group_discard(
            self.room_group_name,
            self.channel_name
        )
        await self.channel_layer.group_discard(
            f"user_{self.user.id}",
            self.channel_name
        )
        await self.channel_layer.group_discard(
            "global_presence",
            self.channel_name
        )

        # Mark user as offline
        await self.update_user_status(self.user.id, 'offline')

    async def receive(self, text_data):
        try:
            data = json.loads(text_data)
        except (ValueError, TypeError):
            return
        if not isinstance(data, dict):
            return
        command = data.get('command') # Expect 'new_message', 'edit_message', 'delete_message', 'add_reaction', 'remove_reaction'

        # Keep-alive: refresh presence liveness so the reaper doesn't expire us.
        if command == 'heartbeat':
            await self.refresh_heartbeat()
            return

        if command == 'presence_sync':
            # Client asks for the current online set right after (re)connect.
            await self.send_presence_snapshot()
            return

        # Fallback for legacy "send" which just had 'message'
        if not command and 'message' in data:
            command = 'new_message'

        user = self.scope['user']

        # Re-verify channel access for mutating actions, so a mid-session ban or
        # group removal takes effect without waiting for a reconnect. (Read-only
        # events like 'typing' are intentionally not re-checked.)
        _MUTATING = {'new_message', 'edit_message', 'delete_message',
                     'add_reaction', 'remove_reaction', 'pin_message', 'toggle_bookmark'}
        if command in _MUTATING and not await self.user_can_access_channel():
            await self.close(code=4403)
            return

        if command == 'new_message':
            message_content = data.get('message')
            if not isinstance(message_content, str):
                return
            parent_id = _message_id(data.get('parent_id'))

            # Reject oversized messages and throttle spammers before doing work.
            if len(message_content or '') > limits.MAX_MESSAGE_LENGTH:
                await self.send(text_data=json.dumps({
                    'type': 'error',
                    'error': f'Message too long (max {limits.MAX_MESSAGE_LENGTH} characters).',
                }))
                return
            if not await limits.check_rate_async(await get_redis(), user.id):
                await self.send(text_data=json.dumps({
                    'type': 'error',
                    'error': 'You are sending messages too quickly. Please slow down.',
                }))
                return

            # Check for slash commands
            if message_content.startswith('/'):
                parsed = commands.parse_command(message_content)
                if parsed:
                    cmd_name, args = parsed
                    channel = await self.get_channel()
                    result = commands.execute_command(cmd_name, args, user, channel)

                    # Send ephemeral response to the user who ran the command
                    await self.send(text_data=json.dumps(result))

                    # If command has a broadcast message, send it to the channel
                    if result.get('broadcast'):
                        msg, mentions = await self.save_message(
                            self.channel_id, user, result['broadcast'], parent_id
                        )
                        await self.channel_layer.group_send(
                            self.room_group_name,
                            {
                                'type': 'chat_message',
                                'id': msg.id,
                                'message': msg.content,
                                'user': user.username,
                                'user_id': user.id,
                                'is_superuser': user.is_superuser,
                                'is_staff': user.is_staff,
                                'is_edited': msg.is_edited,
                                'timestamp': iso_utc(msg.timestamp),
                                'parent_id': parent_id
                            }
                        )
                        await self.broadcast_channel_activity(msg.channel_id, user.id)
                        # Slash-command broadcasts are messages too: notify
                        # DM members, mentioned users and channel members.
                        from .notifications import anotify_new_message
                        await anotify_new_message(msg)
                    return  # Don't process as regular message

            try:
                # save_message now returns (message, mentioned_users_list)
                msg, mentions = await self.save_message(self.channel_id, user, message_content, parent_id)
                
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'chat_message',
                        'id': msg.id,
                        'message': msg.content,
                        'user': user.username,
                        'user_id': user.id,
                        'is_superuser': user.is_superuser,
                        'is_staff': user.is_staff,
                        'is_edited': msg.is_edited,
                        'timestamp': iso_utc(msg.timestamp),
                        'parent_id': parent_id
                    }
                )
                
                # Live unread badges for everyone else who can see the channel.
                await self.broadcast_channel_activity(msg.channel_id, user.id)

                # One notification per recipient (mention > DM > channel
                # message), skipping the sender, users without access, users
                # who muted this channel and users with do-not-disturb on.
                from .notifications import anotify_new_message
                await anotify_new_message(msg)

                # Initiate Link Preview Fetch (Async). Inside the try so a failed
                # save_message doesn't reference an undefined `msg`.
                asyncio.create_task(self.process_link_previews(msg.id, msg.content))
            except Exception as e:
                logger.exception("Error processing new_message: %s", e)

        elif command == 'edit_message':
            msg_id = _message_id(data.get('message_id'))
            new_content = data.get('message')
            if msg_id is None or not isinstance(new_content, str):
                return
            if len(new_content or '') > limits.MAX_MESSAGE_LENGTH:
                await self.send(text_data=json.dumps({
                    'type': 'error',
                    'error': f'Message too long (max {limits.MAX_MESSAGE_LENGTH} characters).',
                }))
                return
            updated_msg = await self.update_message(msg_id, user, new_content)
            
            if updated_msg:
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'message_updated',
                        'id': updated_msg.id,
                        'message': updated_msg.content,
                        'is_edited': True,
                        'edited_at': iso_utc(updated_msg.updated_at),
                    }
                )
        
        elif command == 'delete_message':
            msg_id = _message_id(data.get('message_id'))
            if msg_id is None:
                return
            deleted_id, parent_id = await self.delete_message(msg_id, user)
            
            if deleted_id:
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'message_deleted',
                        'id': deleted_id,
                        'parent_id': parent_id
                    }
                )


        elif command == 'add_reaction':
            msg_id = _message_id(data.get('message_id'))
            if msg_id is None:
                return
            emoji = data.get('emoji')
            if not is_valid_reaction_emoji(emoji):
                await self.send(text_data=json.dumps({
                    'type': 'error',
                    'error': 'Invalid reaction emoji.',
                }))
                return
            reaction = await self.add_reaction(msg_id, user, emoji)
            
            if reaction:
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'reaction_update',
                        'id': msg_id,
                        'action': 'add',
                        'emoji': emoji,
                        'user': user.username,
                        'user_id': user.id
                    }
                )

        elif command == 'pin_message':
            msg_id = _message_id(data.get('message_id'))
            if msg_id is None:
                return
            msg = await self.toggle_pin_message(msg_id, user)
            if msg:
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'message_pinned',
                        'id': msg.id,
                        'is_pinned': msg.is_pinned
                    }
                )

        elif command == 'toggle_bookmark':
            msg_id = _message_id(data.get('message_id'))
            if msg_id is None:
                return
            is_bookmarked = await self.toggle_bookmark(msg_id, user)
            # Send response only to the user who toggled (bookmarks are private)
            await self.send(text_data=json.dumps({
                'type': 'bookmark_update',
                'id': msg_id,
                'is_bookmarked': is_bookmarked
            }))

        elif command == 'typing':
            # Broadcast typing event to room group
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'user_typing',
                    'user': user.username
                }
            )

        elif command == 'remove_reaction':
            msg_id = _message_id(data.get('message_id'))
            if msg_id is None:
                return
            emoji = data.get('emoji')
            if not isinstance(emoji, str):
                return
            removed = await self.remove_reaction(msg_id, user, emoji)
            
            if removed:
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'reaction_update',
                        'id': msg_id,
                        'action': 'remove',
                        'emoji': emoji,
                        'user': user.username,
                        'user_id': user.id
                    }
                )

    async def broadcast_channel_activity(self, channel_id, sender_id):
        await self.channel_layer.group_send(GLOBAL_GROUP, activity_event(channel_id, sender_id))

    @database_sync_to_async
    def save_message(self, channel_id, user, message, parent_id=None):
        channel = Channel.objects.get(id=channel_id)
        parent = None
        if parent_id:
            try:
                # Parent must live in this same channel.
                parent = Message.objects.get(id=parent_id, channel_id=channel_id)
                # Threads are one level deep: replying to a reply attaches to
                # the top-level parent (same as /api/v1).
                if parent.parent_id is not None:
                    parent = parent.parent
            except (Message.DoesNotExist, ValueError, TypeError):
                pass
        
        msg = Message.objects.create(channel=channel, user=user, content=message, parent=parent)
        
        # Parse mentions
        import re
        mentions = []
        # Regex for @username
        # Assume valid username Chars are word chars.
        potential_mentions = re.findall(r'@(\w+)', message)
        
        users_mentioned = User.objects.none()
        if potential_mentions:
            # Find distinct users
            users_mentioned = User.objects.filter(username__in=potential_mentions).exclude(id=user.id)
            mentions = list(users_mentioned)
            
        # For DMs, notify all other members even if not explicitly mentioned
        if channel.is_private and not channel.group:
             for member in channel.members.exclude(id=user.id):
                 if member not in mentions:
                     mentions.append(member)
            
        return msg, mentions

    @database_sync_to_async
    def get_channel(self):
        """Get the current channel object."""
        return Channel.objects.get(id=self.channel_id)

    @database_sync_to_async
    def user_can_access_channel(self):
        """Check whether self.user may access the connected channel."""
        from .permissions import user_can_access_channel
        try:
            channel = Channel.objects.get(id=self.channel_id)
        except Channel.DoesNotExist:
            return False
        return user_can_access_channel(self.user, channel)

    async def notification(self, event):
        await self.send(text_data=json.dumps({
            'type': 'notification',
            'channel_id': event.get('channel_id', 0),
            'message_id': event.get('message_id', 0),
            'sender': event.get('sender', ''),
            'content': event.get('content', ''),
            'channel_name': event.get('channel_name'),
            'kind': event.get('kind'),
            'is_dm': event.get('is_dm', False),
            'title': event.get('title'),
            'body': event.get('body'),
            'link': event.get('link'),
        }))

    async def channel_deleted(self, event):
        await self.send(text_data=json.dumps({
            'type': 'channel_deleted',
            'channel_id': event['channel_id'],
            'channel_name': event.get('channel_name'),
            'deleted_by': event.get('deleted_by')
        }))

    @database_sync_to_async
    def update_message(self, msg_id, user, new_content):
        try:
            msg = Message.objects.get(id=msg_id, channel_id=self.channel_id)
            # Only the author may edit a message.
            if msg.user == user:
                msg.content = new_content
                msg.is_edited = True
                msg.save()
                return msg
        except Message.DoesNotExist:
            pass
        return None

    @database_sync_to_async
    def delete_message(self, msg_id, user):
        try:
            msg = Message.objects.get(id=msg_id, channel_id=self.channel_id)
            # Allow author or superuser to delete
            if msg.user == user or user.is_superuser:
                parent_id = msg.parent_id
                msg.delete()
                return msg_id, parent_id
        except Message.DoesNotExist:
            pass
        return None, None

    @database_sync_to_async
    def toggle_pin_message(self, msg_id, user):
        # Pinning is channel-wide, so restrict it to moderators (staff/superuser).
        if not (user.is_staff or user.is_superuser):
            return None
        try:
            msg = Message.objects.get(id=msg_id, channel_id=self.channel_id)
            msg.is_pinned = not msg.is_pinned
            msg.save()
            return msg
        except Message.DoesNotExist:
            return None

    @database_sync_to_async
    def toggle_bookmark(self, msg_id, user):
        """Toggle bookmark for a message. Returns True if bookmarked, False if removed."""
        from .models import MessageBookmark
        try:
            msg = Message.objects.get(id=msg_id, channel_id=self.channel_id)
            bookmark, created = MessageBookmark.objects.get_or_create(
                user=user, message=msg
            )
            if not created:
                # Already existed, so remove it
                bookmark.delete()
                return False
            return True
        except Message.DoesNotExist:
            return False

    @database_sync_to_async
    def add_reaction(self, msg_id, user, emoji):
        if not is_valid_reaction_emoji(emoji):
            return False
        try:
            msg = Message.objects.get(id=msg_id, channel_id=self.channel_id)
            # Use get_or_create to avoid duplicates if unique constraint exists
            Reaction.objects.get_or_create(message=msg, user=user, emoji=emoji)
            return True
        except Message.DoesNotExist:
            return False

    @database_sync_to_async
    def remove_reaction(self, msg_id, user, emoji):
        # We can use filter().delete() which handles non-existence gracefully
        count, _ = Reaction.objects.filter(
            message_id=msg_id, message__channel_id=self.channel_id, user=user, emoji=emoji
        ).delete()
        return count > 0

    async def chat_message(self, event):
        payload = {
            'type': 'new_message', 
            'id': event['id'],
            'message': event['message'],
            'user': event['user'],
            'user_id': event.get('user_id'),
            'is_superuser': event.get('is_superuser', False),
            'is_staff': event.get('is_staff', False),
            'timestamp': event['timestamp'],
            'is_edited': event.get('is_edited', False),
            'is_pinned': event.get('is_pinned', False),
            'parent_id': event.get('parent_id')
        }

        if 'attachment' in event:
            payload['attachment'] = event['attachment']
            
        await self.send(text_data=json.dumps(payload))
        # This socket's user is viewing the room, so the message is seen now.
        # Advance their read position so it doesn't show as unread when they
        # go Back to Channels.
        await self.mark_channel_read()

    @database_sync_to_async
    def mark_channel_read(self):
        ChannelReadState.objects.update_or_create(
            user_id=self.user.id,
            channel_id=self.channel_id,
            defaults={'last_read_at': timezone.now()},
        )

    async def message_updated(self, event):
        # This event covers both edits (carries 'message') and link-preview
        # updates (carries 'link_preview'); include only what's present.
        payload = {'type': 'message_updated', 'id': event['id']}
        if 'message' in event:
            payload['message'] = event['message']
            payload['is_edited'] = True
            if event.get('edited_at'):
                payload['edited_at'] = event['edited_at']
        if 'link_preview' in event:
            payload['link_preview'] = event['link_preview']
        await self.send(text_data=json.dumps(payload))

    async def message_deleted(self, event):
        await self.send(text_data=json.dumps({
            'type': 'message_deleted',
            'id': event['id'],
            'parent_id': event.get('parent_id')
        }))

    async def message_pinned(self, event):
        await self.send(text_data=json.dumps({
            'type': 'message_pinned',
            'id': event['id'],
            'is_pinned': event['is_pinned']
        }))


    async def reaction_update(self, event):
        await self.send(text_data=json.dumps({
            'type': 'reaction_update',
            'id': event['id'],
            'action': event['action'],
            'emoji': event['emoji'],
            'user': event['user'],
            'user_id': event['user_id']
        }))
    async def user_typing(self, event):
        await self.send(text_data=json.dumps({
            'type': 'user_typing',
            'user': event['user']
        }))

    @database_sync_to_async
    def save_link_preview(self, message_id, preview_data):
        from .utils import safe_http_url as _safe_preview_image
        msg = Message.objects.get(id=message_id)
        # Avoid duplicates
        if not LinkPreview.objects.filter(message=msg, url=preview_data['url']).exists():
            LinkPreview.objects.create(
                message=msg,
                url=preview_data['url'],
                title=preview_data['title'],
                description=preview_data['description'],
                image_url=_safe_preview_image(preview_data['image_url']),
                site_name=preview_data['site_name']
            )

    async def process_link_previews(self, message_id, content):
        urls = extract_urls(content)
        if not urls:
            return

        # Limit to first 3 links to avoid spam
        for url in urls[:3]:
            # Run blocking I/O in executor
            data = await asyncio.to_thread(fetch_opengraph_data, url)
            if data:
                await self.save_link_preview(message_id, data)
                
                # Notify clients to update the message
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'message_updated',
                        'id': message_id,
                        'link_preview': data
                    }
                )
