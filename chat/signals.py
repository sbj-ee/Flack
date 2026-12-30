"""Auth signal receivers that log login/logout/failed-login events."""
from django.contrib.auth.signals import (
    user_logged_in, user_logged_out, user_login_failed,
)
from django.dispatch import receiver

from .events import log_user_event
from . import limits
from .geofence import client_ip_from_request


@receiver(user_logged_in)
def on_logged_in(sender, request, user, **kwargs):
    log_user_event('login', request=request, user=user)
    # A successful login clears only this (IP, username) brute-force counter.
    if request:
        limits.clear_login_failures(client_ip_from_request(request), user.get_username())


@receiver(user_logged_out)
def on_logged_out(sender, request, user, **kwargs):
    log_user_event('logout', request=request, user=user)


@receiver(user_login_failed)
def on_login_failed(sender, credentials, request=None, **kwargs):
    # Never log the password; only the attempted username.
    log_user_event(
        'login_failed',
        request=request,
        username=credentials.get('username', '-'),
    )
    if request:
        limits.record_login_failure(client_ip_from_request(request), credentials.get('username'))
