"""Generate a VAPID keypair for Web Push.

Prints the environment lines to paste into /etc/flack/flack.env. Keys are
generated fresh on every run and never written to disk by this command.

    python manage.py generate_vapid_keys [--subject mailto:you@example.com]
"""
import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.core.management.base import BaseCommand


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def generate_vapid_keypair():
    """Return (public_key, private_key) as unpadded base64url strings.

    public_key is the 65-byte uncompressed P-256 point (the browser's
    applicationServerKey); private_key is the raw 32-byte secret scalar
    (accepted by pywebpush / py_vapid).
    """
    private = ec.generate_private_key(ec.SECP256R1())
    raw_private = private.private_numbers().private_value.to_bytes(32, 'big')
    raw_public = private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64url(raw_public), _b64url(raw_private)


class Command(BaseCommand):
    help = 'Generate a VAPID (EC P-256) keypair for Web Push and print the env lines.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--subject', default='mailto:admin@example.com',
            help='Contact URI for push services (mailto: or https:).',
        )

    def handle(self, *args, **options):
        subject = options['subject']
        if not subject.startswith(('mailto:', 'https://')):
            self.stderr.write('Subject must start with mailto: or https://')
            raise SystemExit(2)
        public_key, private_key = generate_vapid_keypair()
        self.stdout.write('# Add these lines to /etc/flack/flack.env (chmod 600), then restart Flack.')
        self.stdout.write('# Keep the private key secret. Do not commit it.')
        self.stdout.write(f'FLACK_VAPID_PUBLIC_KEY={public_key}')
        self.stdout.write(f'FLACK_VAPID_PRIVATE_KEY={private_key}')
        self.stdout.write(f'FLACK_VAPID_SUBJECT={subject}')
