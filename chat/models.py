from django.db import models
from django.core.exceptions import ValidationError
from django.contrib.auth.models import User, Group

# US states + DC, stored as 2-letter codes. Used for registration city/state.
US_STATES = [
    ('AL', 'Alabama'), ('AK', 'Alaska'), ('AZ', 'Arizona'), ('AR', 'Arkansas'),
    ('CA', 'California'), ('CO', 'Colorado'), ('CT', 'Connecticut'),
    ('DE', 'Delaware'), ('DC', 'District of Columbia'), ('FL', 'Florida'),
    ('GA', 'Georgia'), ('HI', 'Hawaii'), ('ID', 'Idaho'), ('IL', 'Illinois'),
    ('IN', 'Indiana'), ('IA', 'Iowa'), ('KS', 'Kansas'), ('KY', 'Kentucky'),
    ('LA', 'Louisiana'), ('ME', 'Maine'), ('MD', 'Maryland'),
    ('MA', 'Massachusetts'), ('MI', 'Michigan'), ('MN', 'Minnesota'),
    ('MS', 'Mississippi'), ('MO', 'Missouri'), ('MT', 'Montana'),
    ('NE', 'Nebraska'), ('NV', 'Nevada'), ('NH', 'New Hampshire'),
    ('NJ', 'New Jersey'), ('NM', 'New Mexico'), ('NY', 'New York'),
    ('NC', 'North Carolina'), ('ND', 'North Dakota'), ('OH', 'Ohio'),
    ('OK', 'Oklahoma'), ('OR', 'Oregon'), ('PA', 'Pennsylvania'),
    ('RI', 'Rhode Island'), ('SC', 'South Carolina'), ('SD', 'South Dakota'),
    ('TN', 'Tennessee'), ('TX', 'Texas'), ('UT', 'Utah'), ('VT', 'Vermont'),
    ('VA', 'Virginia'), ('WA', 'Washington'), ('WV', 'West Virginia'),
    ('WI', 'Wisconsin'), ('WY', 'Wyoming'),
]

class Channel(models.Model):
    name = models.CharField(max_length=100)
    topic = models.CharField(max_length=255, blank=True, default='', help_text="Channel topic or description")
    is_private = models.BooleanField(default=False)  # For DMs or private channels
    members = models.ManyToManyField(User, related_name='channels')
    group = models.ForeignKey(Group, on_delete=models.CASCADE, null=True, blank=True, related_name='channels')

    def __str__(self):
        return self.name

class Message(models.Model):
    channel = models.ForeignKey(Channel, on_delete=models.CASCADE, related_name='messages')
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    content = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_edited = models.BooleanField(default=False)
    is_pinned = models.BooleanField(default=False)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='replies')

    class Meta:
        ordering = ['timestamp']

class Reaction(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name='reactions')
    emoji = models.CharField(max_length=10)
    
    class Meta:
        unique_together = ('user', 'message', 'emoji')

class FileAttachment(models.Model):
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name='attachments')
    file = models.FileField(upload_to='attachments/')
    
    @property
    def filename(self):
        import os
        return os.path.basename(self.file.name)

class GroupBan(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='group_bans')
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name='bans')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'group')
        
    def __str__(self):
        return f"{self.user.username} banned from {self.group.name}"

class UserStatus(models.Model):
    AVATAR_PRESET_CHOICES = [
        ('alien_blue', 'Blue alien'),
        ('alien_green', 'Green alien'),
        ('alien_orange', 'Orange alien'),
        ('alien_pink', 'Pink alien'),
        ('alien_purple', 'Purple alien'),
    ]

    THEME_CHOICES = [
        ('agua', 'Agua'),
        ('groovy', 'Groovy'),
        ('chili', 'Chili Pepper'),
    ]

    GENDER_CHOICES = [
        ('M', 'Male'),
        ('F', 'Female'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='status')
    is_online = models.BooleanField(default=False)
    theme = models.CharField(
        max_length=20,
        choices=THEME_CHOICES,
        default='agua',
        help_text="UI color theme.",
    )
    last_seen = models.DateTimeField(auto_now=True)
    birth_date = models.DateField(null=True, blank=True, help_text="Required at registration; user must be 21+")
    gender = models.CharField(
        max_length=1,
        blank=True,
        default='',
        choices=GENDER_CHOICES,
        help_text="Required at registration.",
    )
    city = models.CharField(max_length=100, blank=True, default='')
    state = models.CharField(max_length=2, blank=True, default='', choices=US_STATES)
    # Admin override: when True, this user may connect regardless of the geofence.
    geofence_override = models.BooleanField(
        default=False,
        help_text="Allow this user to connect from any location, bypassing the geofence.",
    )
    avatar = models.ImageField(upload_to='avatars/', null=True, blank=True)
    avatar_preset = models.CharField(max_length=50, blank=True, null=True, choices=AVATAR_PRESET_CHOICES, help_text="Name of pixel art preset, e.g. 'alien_green'")
    status_message = models.CharField(max_length=100, blank=True, null=True)
    status_emoji = models.CharField(max_length=10, blank=True, null=True)
    do_not_disturb = models.BooleanField(
        default=False,
        help_text="Suppress all notifications while on.",
    )
    timezone = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text="IANA timezone (e.g. America/Chicago) used to display message times. Blank = server local.",
    )

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        if update_fields is None or 'avatar_preset' in update_fields:
            allowed = [value for value, _ in self.AVATAR_PRESET_CHOICES]
            if self.avatar_preset not in (None, '') and self.avatar_preset not in allowed:
                raise ValidationError({'avatar_preset': 'Select a valid avatar preset.'})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.username} is {'online' if self.is_online else 'offline'}"


class ChannelMute(models.Model):
    """A user has muted notifications for a channel."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='channel_mutes')
    channel = models.ForeignKey(Channel, on_delete=models.CASCADE, related_name='mutes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'channel')

    def __str__(self):
        return f"{self.user.username} muted {self.channel.name}"

class ChannelReadState(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='read_states')
    channel = models.ForeignKey(Channel, on_delete=models.CASCADE, related_name='read_states')
    last_read_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'channel')
class LinkPreview(models.Model):
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name='link_previews')
    url = models.URLField()
    title = models.CharField(max_length=255, blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    image_url = models.URLField(blank=True, null=True)
    site_name = models.CharField(max_length=100, blank=True, null=True)

    def __str__(self):
        return self.title or self.url


class ScheduledMessage(models.Model):
    """A message scheduled for future delivery."""
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('sent', 'Sent'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    ]

    channel = models.ForeignKey(Channel, on_delete=models.CASCADE, related_name='scheduled_messages')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='scheduled_messages')
    content = models.TextField()
    scheduled_for = models.DateTimeField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    job_id = models.CharField(max_length=100, unique=True, null=True, blank=True)
    error_message = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['scheduled_for']

    def __str__(self):
        return f"Scheduled by {self.user.username} for {self.scheduled_for}"


class GeofenceRule(models.Model):
    """A geofence center + radius. A connection is allowed if it falls within
    ANY enabled rule (so multiple regions can be permitted)."""
    name = models.CharField(max_length=120)
    latitude = models.FloatField()
    longitude = models.FloatField()
    radius_miles = models.FloatField(default=100)
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.radius_miles} mi)"


class GeofenceAllowlist(models.Model):
    """An IP or CIDR that always bypasses the geofence."""
    cidr = models.CharField(max_length=64, unique=True)
    note = models.CharField(max_length=200, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['cidr']

    def __str__(self):
        return self.cidr


class Contact(models.Model):
    """A user's private, personal saved contact (another user).

    Visible only to the owner; used to build a personal contact list.
    """
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='contacts')
    contact_user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='contact_of')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('owner', 'contact_user')
        ordering = ['contact_user__username']

    def __str__(self):
        return f"{self.owner.username} → {self.contact_user.username}"


class MessageBookmark(models.Model):
    """User's bookmarked messages for later reference."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='bookmarks')
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name='bookmarks')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'message')
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} bookmarked message {self.message.id}"


class GroupAccessRequest(models.Model):
    """A user's request to be added to a group, reviewed by an admin."""
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('denied', 'Denied'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='group_requests')
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name='access_requests')
    message = models.TextField(blank=True, default='')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='resolved_group_requests',
    )

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} -> {self.group.name} ({self.status})"


class InviteToken(models.Model):
    """A single-use, admin-issued invitation link.

    Only the SHA-256 hash of the raw token is stored, so the raw invite link
    (and its QR code) can only be shown once, right after the invite is created.
    """
    DEFAULT_EXPIRY_HOURS = 72
    MIN_EXPIRY_HOURS = 1
    MAX_EXPIRY_HOURS = 720  # 30 days

    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    # Non-secret identifier for the admin list (first chars of the hash).
    token_prefix = models.CharField(max_length=12, blank=True, default='')
    label = models.CharField(max_length=120, blank=True, default='')
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_invites',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    used_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='used_invite',
    )
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    @staticmethod
    def hash_token(raw_token):
        import hashlib
        return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()

    @property
    def status(self):
        from django.utils import timezone
        if self.used_at is not None:
            return 'Used'
        if self.revoked_at is not None:
            return 'Revoked'
        if self.expires_at <= timezone.now():
            return 'Expired'
        return 'Active'

    @property
    def is_active(self):
        return self.status == 'Active'

    def __str__(self):
        return f"Invite #{self.pk} ({self.status})"


class PushSubscription(models.Model):
    """A browser Web Push subscription for one user on one device.

    Push endpoints can be long (well over 200 characters), so the URL is kept
    in a TextField and uniqueness is enforced on its SHA-256 hash, which stays
    portable across databases that can't index long text columns.
    """
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='push_subscriptions',
    )
    endpoint = models.TextField()
    endpoint_hash = models.CharField(max_length=64, unique=True, editable=False)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    user_agent = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    @staticmethod
    def hash_endpoint(endpoint):
        import hashlib
        return hashlib.sha256(endpoint.encode('utf-8')).hexdigest()

    def save(self, *args, **kwargs):
        self.endpoint_hash = self.hash_endpoint(self.endpoint)
        super().save(*args, **kwargs)

    def subscription_info(self):
        """The dict pywebpush.webpush() expects."""
        return {'endpoint': self.endpoint, 'keys': {'p256dh': self.p256dh, 'auth': self.auth}}

    def __str__(self):
        return f"Push subscription #{self.pk} for {self.user_id}"


class OutgoingWebhook(models.Model):
    """An admin-configured HTTP endpoint that receives a JSON POST when a new
    message @mentions a target user or is sent in a direct message with one.

    ``target_usernames`` is an optional comma-separated list of usernames to
    watch (case-insensitive); blank means any user. ``secret``, when set, is
    used to sign each delivery with HMAC-SHA256 (X-Hub-Signature-256).
    """
    name = models.CharField(max_length=100)
    url = models.URLField(max_length=500)
    secret = models.CharField(max_length=255, blank=True, default='')
    enabled = models.BooleanField(default=True)
    target_usernames = models.CharField(max_length=500, blank=True, default='')
    on_mention = models.BooleanField(default=True)
    on_dm = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name', 'id']

    def parsed_target_usernames(self):
        """Normalized set of lowercased target usernames (empty = any user)."""
        names = set()
        for part in (self.target_usernames or '').replace(';', ',').split(','):
            for token in part.split():
                token = token.strip().lstrip('@').lower()
                if token:
                    names.add(token)
        return names

    @property
    def is_signed(self):
        return bool(self.secret)

    def __str__(self):
        return self.name


class APIToken(models.Model):
    """Per-user API token for /api/v1. Only the SHA-256 hash of the token is
    stored; the raw token (flk_...) is shown once at creation and never logged."""

    SCOPE_FULL = 'full'
    SCOPE_READ = 'read'
    SCOPE_CHOICES = [(SCOPE_FULL, 'Full access'), (SCOPE_READ, 'Read-only')]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='api_tokens')
    name = models.CharField(max_length=80, blank=True, default='')
    token_hash = models.CharField(max_length=64, unique=True)
    token_prefix = models.CharField(max_length=12)
    scope = models.CharField(max_length=8, choices=SCOPE_CHOICES, default=SCOPE_FULL)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)  # null = never expires

    class Meta:
        ordering = ['-id']

    def __str__(self):
        return f"{self.token_prefix}… ({self.user.username})"

    @property
    def is_active(self):
        return self.revoked_at is None and not self.is_expired

    @property
    def is_expired(self):
        from django.utils import timezone
        return self.expires_at is not None and self.expires_at <= timezone.now()
