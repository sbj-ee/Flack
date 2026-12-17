"""Branded invite QR codes, generated locally (no external services).

The QR code uses error-correction level H (recovers ~30% of damaged codewords).
A Flack badge (the app icon in a rounded square) sits in the center, surrounded
by a white quiet-zone border. Badge + border together cover at most ~20% of the
QR code's width (about 1.7% of its area), leaving a wide safety margin under the
30% recovery capacity.
"""
import base64
import io
import os

import qrcode
from PIL import Image, ImageDraw
from qrcode.constants import ERROR_CORRECT_H

_ICON_PATH = os.path.join(os.path.dirname(__file__), 'static', 'chat', 'images', 'favicon.png')

# Fraction of the QR image width taken by the badge including its white border.
CENTER_FRACTION = 0.13
# Supersampling factor for smooth rounded corners.
_SS = 4


def make_qr(data):
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_H, box_size=12, border=4)
    qr.add_data(data)
    qr.make(fit=True)
    return qr


def _badge(size):
    """Rounded Flack icon with a white rounded border, size x size px."""
    big = size * _SS
    border = max(2 * _SS, int(big * 0.07))
    canvas = Image.new('RGBA', (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    radius = int(big * 0.22)
    draw.rounded_rectangle([0, 0, big - 1, big - 1], radius=radius, fill=(255, 255, 255, 255))
    inner = big - 2 * border
    icon = Image.open(_ICON_PATH).convert('RGB').resize((inner, inner), Image.LANCZOS)
    mask = Image.new('L', (inner, inner), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, inner - 1, inner - 1], radius=max(1, radius - border), fill=255)
    canvas.paste(icon, (border, border), mask)
    return canvas.resize((size, size), Image.LANCZOS)


def branded_qr_png(data):
    """Return PNG bytes of a branded QR code encoding ``data``."""
    qr = make_qr(data)
    img = qr.make_image(fill_color='black', back_color='white').convert('RGBA')
    width, height = img.size
    badge_size = int(min(width, height) * CENTER_FRACTION)
    badge = _badge(badge_size)
    img.alpha_composite(badge, ((width - badge_size) // 2, (height - badge_size) // 2))
    out = io.BytesIO()
    img.convert('RGB').save(out, format='PNG', optimize=True)
    return out.getvalue()


def branded_qr_data_uri(data):
    return 'data:image/png;base64,' + base64.b64encode(branded_qr_png(data)).decode('ascii')
