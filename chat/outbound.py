"""Hardened outbound HTTP for server-initiated requests (outgoing webhooks
and link previews).

Rules applied to every request and every redirect hop:
  - only http:// and https:// URLs with a host, and no credentials;
  - only ports 80 and 443;
  - the host must resolve only to public addresses (see
    ``chat.utils._is_public_ip``), unless private targets are explicitly
    allowed for that caller;
  - the connection goes to the address that was just validated (the IP is
    pinned), so a DNS answer that changes between the check and the connect
    (DNS rebinding) cannot redirect the request to an internal host;
  - redirects are followed manually, and each hop is validated again.

For HTTPS the TLS handshake still uses the original hostname for SNI and
certificate verification.
"""
import http.client
import logging
import socket
import ssl
from urllib.parse import urljoin, urlsplit

from .utils import _is_public_ip

logger = logging.getLogger(__name__)

ALLOWED_PORTS = (80, 443)
MAX_REDIRECTS = 3
REDIRECT_STATUSES = (301, 302, 303, 307, 308)


class UnsafeURL(ValueError):
    """The URL is not allowed as an outbound target."""


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, pinned_ip, port, timeout):
        super().__init__(host, port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self):
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, pinned_ip, port, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._pinned_ip = pinned_ip

    def connect(self):
        sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        # server_hostname keeps SNI and certificate checks on the real name.
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _is_allowed_private_ip(ip_str):
    """When private targets are opted in, still refuse link-local (cloud
    metadata), multicast, reserved and unspecified addresses."""
    import ipaddress
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if getattr(ip, 'ipv4_mapped', None):
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return False
    return True


def resolve_target(url, allow_private=False):
    """Validate ``url`` and return ``(parts, port, pinned_ip)``.

    Raises ``UnsafeURL`` when the URL must not be fetched.
    """
    if not isinstance(url, str) or not url or any(ch.isspace() for ch in url):
        raise UnsafeURL('invalid URL')
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise UnsafeURL('invalid URL')
    if parts.scheme not in ('http', 'https') or not host:
        raise UnsafeURL('only http and https URLs are allowed')
    if parts.username is not None or parts.password is not None:
        raise UnsafeURL('URLs with credentials are not allowed')
    if port is None:
        port = 443 if parts.scheme == 'https' else 80
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise UnsafeURL('host could not be resolved')
    addrs = []
    for info in infos:
        ip = info[4][0]
        if ip not in addrs:
            addrs.append(ip)
    if not addrs:
        raise UnsafeURL('host could not be resolved')
    check = _is_allowed_private_ip if allow_private else _is_public_ip
    if not all(check(ip) for ip in addrs):
        raise UnsafeURL('host resolves to a non-public address')
    if port not in ALLOWED_PORTS:
        # An opted-in internal receiver may listen on another port; public
        # targets are always limited to 80 and 443.
        internal = allow_private and not any(_is_public_ip(ip) for ip in addrs)
        if not internal:
            raise UnsafeURL('only ports 80 and 443 are allowed')
    return parts, port, addrs[0]


def check_url(url, allow_private=False):
    """Return an error string, or None if ``url`` is an allowed target."""
    try:
        resolve_target(url, allow_private=allow_private)
    except UnsafeURL as exc:
        return str(exc)
    return None


def _request_once(method, url, allow_private, timeout, body=None, headers=None, max_bytes=None):
    parts, port, pinned_ip = resolve_target(url, allow_private=allow_private)
    cls = _PinnedHTTPSConnection if parts.scheme == 'https' else _PinnedHTTPConnection
    conn = cls(parts.hostname, pinned_ip, port, timeout)
    path = parts.path or '/'
    if parts.query:
        path += '?' + parts.query
    try:
        conn.request(method, path, body=body, headers=dict(headers or {}))
        resp = conn.getresponse()
        content = b''
        if max_bytes is not None:
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                content += chunk
                if len(content) >= max_bytes:
                    content = content[:max_bytes]
                    break
        else:
            resp.read(65536)
        return resp.status, resp.getheader('Location'), content
    finally:
        conn.close()


def request(method, url, allow_private=False, timeout=5, body=None, headers=None,
            max_bytes=None, follow_redirects=False, max_redirects=MAX_REDIRECTS):
    """Perform a validated, IP-pinned request.

    Returns ``(status, final_url, content)``. Raises ``UnsafeURL`` if the URL
    or any redirect hop is not allowed, and ``OSError``/``http.client`` errors
    on network failures. With ``follow_redirects`` false, a redirect response
    is returned as-is and never followed.
    """
    current = url
    for _ in range(max_redirects + 1):
        status, location, content = _request_once(
            method, current, allow_private, timeout, body=body, headers=headers,
            max_bytes=max_bytes)
        if follow_redirects and status in REDIRECT_STATUSES and location and method in ('GET', 'HEAD'):
            current = urljoin(current, location)
            continue
        return status, current, content
    raise UnsafeURL('too many redirects')
