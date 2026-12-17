"""Custom password-strength validators.

Wired up via AUTH_PASSWORD_VALIDATORS in settings.py, so they run anywhere
Django validates a password (registration, password change) — see also the
admin password set/reset paths which call validate_password() explicitly.
"""
import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _


class LetterValidator:
    def validate(self, password, user=None):
        if not re.search(r'[A-Za-z]', password or ''):
            raise ValidationError(
                _("This password must contain at least one letter."),
                code='password_no_letter',
            )

    def get_help_text(self):
        return _("Your password must contain at least one letter.")


class NumberValidator:
    def validate(self, password, user=None):
        if not re.search(r'\d', password or ''):
            raise ValidationError(
                _("This password must contain at least one number."),
                code='password_no_number',
            )

    def get_help_text(self):
        return _("Your password must contain at least one number.")


class SpecialCharacterValidator:
    # Anything that isn't a letter or digit counts as special.
    SPECIAL_RE = re.compile(r'[^A-Za-z0-9]')

    def validate(self, password, user=None):
        if not self.SPECIAL_RE.search(password or ''):
            raise ValidationError(
                _("This password must contain at least one special character (e.g. !@#$%)."),
                code='password_no_special',
            )

    def get_help_text(self):
        return _("Your password must contain at least one special character (e.g. !@#$%).")
