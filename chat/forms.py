from datetime import date

from django import forms
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
from django.contrib.admin.forms import AdminAuthenticationForm
from .models import Message, Channel, US_STATES, UserStatus as _UserStatus

# Minimum age required to register/use the site.
MINIMUM_AGE = 21


class LoginThrottleMixin:
    """Block login after too many failed attempts for an (IP, username) pair
    or from one IP overall. The counters are incremented by the user_login_failed
    signal."""

    def clean(self):
        from . import limits
        from .geofence import client_ip_from_request
        ip = client_ip_from_request(self.request) if self.request else None
        username = self.cleaned_data.get('username')
        if ip and limits.is_login_locked(ip, username):
            mins = max(1, (limits.login_lockout_remaining(ip, username) + 59) // 60)
            raise forms.ValidationError(
                f"Too many failed login attempts. Please try again in about {mins} minute(s).",
                code='locked_out',
            )
        return super().clean()


class ThrottledAuthenticationForm(LoginThrottleMixin, AuthenticationForm):
    pass


class ThrottledAdminAuthenticationForm(LoginThrottleMixin, AdminAuthenticationForm):
    pass


def _age_on(birth_date, today=None):
    """Return the age in whole years for ``birth_date`` as of ``today``."""
    today = today or date.today()
    return today.year - birth_date.year - (
        (today.month, today.day) < (birth_date.month, birth_date.day)
    )


class RegistrationForm(UserCreationForm):
    """User registration with a required birth date and 21+ acknowledgment."""

    birth_date = forms.DateField(
        required=True,
        widget=forms.DateInput(attrs={'type': 'date'}),
        label='Date of birth',
    )
    gender = forms.ChoiceField(
        required=True,
        label='Gender',
        choices=[('', '— Select gender —')] + list(_UserStatus.GENDER_CHOICES),
    )
    city = forms.CharField(max_length=100, required=True, label='City')
    state = forms.ChoiceField(
        required=True,
        label='State',
        choices=[('', '— Select state —')] + list(US_STATES),
    )
    age_acknowledgment = forms.BooleanField(
        required=True,
        label='I confirm that I am at least 21 years old',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound and self.errors:
            # Don't pull focus back to the username after a failed submit; the
            # password field is focused instead when the password was rejected.
            self.fields['username'].widget.attrs.pop('autofocus', None)

    def _post_clean(self):
        super()._post_clean()
        # UserCreationForm reports password-strength errors on password2.
        # Mirror them onto password1 so the password field itself is marked
        # invalid (aria-invalid) and the message sits beside it.
        strength_errors = [
            err for err in self.errors.as_data().get('password2', [])
            if err.code != 'password_mismatch'
        ]
        if strength_errors and 'password1' not in self.errors:
            self.add_error('password1', strength_errors)

    def clean_birth_date(self):
        birth_date = self.cleaned_data['birth_date']
        today = date.today()
        if birth_date > today:
            raise forms.ValidationError('Birth date cannot be in the future.')
        if _age_on(birth_date, today) < MINIMUM_AGE:
            raise forms.ValidationError(
                f'You must be at least {MINIMUM_AGE} years old to register.'
            )
        return birth_date

class MessageForm(forms.ModelForm):
    class Meta:
        model = Message
        fields = ['channel', 'content']
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['attachment'] = forms.FileField(required=False)  # For file uploads

    # Cap uploads to avoid disk-fill / memory abuse.
    MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024  # 10 MB

    def clean_attachment(self):
        attachment = self.cleaned_data.get('attachment')
        if attachment:
            import os
            if attachment.size > self.MAX_ATTACHMENT_SIZE:
                raise forms.ValidationError('File too large. Maximum size is 10 MB.')
            try:
                from PIL import Image
            except ImportError:
                import warnings
                warnings.warn("Pillow is not installed. Image verification skipped.")
                Image = None

            ext = os.path.splitext(attachment.name)[1].lower()
            valid_extensions = ['.pdf', '.png', '.jpg', '.jpeg', '.gif', '.txt']
            if ext not in valid_extensions:
                raise forms.ValidationError('Unsupported file extension. Allowed: pdf, png, jpg, jpeg, gif, txt')
            
            # If it's an image and Pillow is available, verify it
            if Image and ext in ['.png', '.jpg', '.jpeg', '.gif']:
                try:
                    # Verify it's a real image
                    img = Image.open(attachment)
                    img.verify()
                    # Reset file pointer for subsequent reads/saves
                    if hasattr(attachment, 'seek'):
                        attachment.seek(0)
                except Exception:
                    raise forms.ValidationError('Invalid or corrupt image file.')
                    
        return attachment

    def clean(self):
        cleaned_data = super().clean()
        content = cleaned_data.get('content')
        attachment = cleaned_data.get('attachment')

        if not content and not attachment:
            raise forms.ValidationError("You must provide either a message or an attachment.")
        from .limits import MAX_MESSAGE_LENGTH
        if content and len(content) > MAX_MESSAGE_LENGTH:
            raise forms.ValidationError(
                f"Message too long (max {MAX_MESSAGE_LENGTH} characters)."
            )
        return cleaned_data

class ChannelForm(forms.ModelForm):
    class Meta:
        model = Channel
        fields = ['name', 'topic', 'group']

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Non-admins may only assign a channel to a group they belong to.
        # Restricting the queryset both filters the dropdown and validates the
        # submitted value server-side (an out-of-list group id is rejected).
        if user is not None and not user.is_superuser:
            self.fields['group'].queryset = user.groups.all()

from .models import UserStatus

def _timezone_choices():
    """Common IANA timezones for the profile picker, US first, then the rest."""
    try:
        from zoneinfo import available_timezones
        all_tz = sorted(available_timezones())
    except Exception:
        all_tz = []
    us = [tz for tz in all_tz if tz.startswith('US/') or tz.startswith('America/')]
    rest = [tz for tz in all_tz if tz not in us and tz != 'UTC']
    ordered = ['UTC'] + us + rest
    return [('', 'Server default')] + [(tz, tz) for tz in ordered]


class UserProfileForm(forms.ModelForm):
    timezone = forms.ChoiceField(
        choices=_timezone_choices,
        required=False,
        help_text="Show message times in this timezone.",
    )

    class Meta:
        model = UserStatus
        fields = ['avatar', 'avatar_preset', 'status_message', 'status_emoji', 'theme', 'gender', 'do_not_disturb', 'timezone']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Theme is optional in the form: when a submission omits it (e.g. a
        # status-only update), keep the user's existing theme rather than
        # failing validation.
        self.fields['theme'].required = False

    def clean(self):
        cleaned_data = super().clean()
        avatar = cleaned_data.get('avatar')
        avatar_preset = cleaned_data.get('avatar_preset')

        # Fall back to the current/default theme when none was submitted.
        if not cleaned_data.get('theme'):
            cleaned_data['theme'] = self.instance.theme or 'agua'

        # Logic: If a new file is uploaded, clear the preset.
        # If a preset is chosen, verify the file field is handled (if needed, but clearing the file input in JS helps for new uploads).
        # However, to clear an *existing* avatar when a preset is chosen, we need to explicitly handle it.
        # But 'avatar' field in cleaned_data only has *new* uploads typically, unless it carries over.
        
        # Actually, simpler logic:
        # If avatar_preset is active, we should use it. 
        # But wait, if they have an image uploaded, we want to maybe delete it or just ignore it?
        # Let's say: If a preset is submitted, we explicitly set avatar to None to clear the DB field?
        
        if avatar_preset:
            cleaned_data['avatar'] = None # This might not trigger a delete of the file, but will unbind it
            if self.instance.avatar:
                self.instance.avatar.delete(save=False) # Delete old file
        
        return cleaned_data
