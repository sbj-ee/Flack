import ipaddress
import logging
import socket
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
import re

logger = logging.getLogger(__name__)

URL_REGEX = r'(https?://[^\s]+)'

# Link-preview fetch hardening (SSRF defense).
MAX_PREVIEW_BYTES = 2 * 1024 * 1024  # Don't download more than 2 MB of HTML.
MAX_REDIRECTS = 3
REQUEST_TIMEOUT = 5


def extract_urls(text):
    return re.findall(URL_REGEX, text)


def _is_public_ip(ip_str):
    """True only for globally-routable addresses (blocks internal targets)."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_multicast or ip.is_reserved or ip.is_unspecified
    )


def _is_safe_preview_url(url):
    """Validate a URL before we let the server fetch it.

    Only http(s), and the host must resolve exclusively to public IPs so a
    user-supplied URL can't reach localhost, the cloud metadata endpoint
    (169.254.169.254), Redis, or other internal services.

    Note: there is a small TOCTOU window because requests re-resolves DNS when
    it connects, so this is not airtight against a determined DNS-rebinding
    attacker. It blocks the practical SSRF vectors (direct internal URLs and
    redirects to them); pinning the resolved IP onto the socket would close
    the remaining gap.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        return False
    host = parsed.hostname
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    addrs = {info[4][0] for info in infos}
    return bool(addrs) and all(_is_public_ip(addr) for addr in addrs)


def fetch_opengraph_data(url):
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (compatible; FlackBot/1.0; +http://example.com)'
        }

        # Follow redirects manually so every hop (including the final target)
        # is re-validated against the SSRF allow-list.
        current_url = url
        response = None
        for _ in range(MAX_REDIRECTS + 1):
            if not _is_safe_preview_url(current_url):
                logger.warning("Refusing to fetch unsafe preview URL: %s", current_url)
                return None
            response = requests.get(
                current_url,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
                stream=True,
            )
            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get('Location')
                response.close()
                if not location:
                    return None
                current_url = urljoin(current_url, location)
                continue
            break
        else:
            # Exhausted the redirect budget without a final response.
            return None

        response.raise_for_status()

        # Read at most MAX_PREVIEW_BYTES so a huge response can't exhaust memory.
        content = b''
        for chunk in response.iter_content(8192):
            content += chunk
            if len(content) >= MAX_PREVIEW_BYTES:
                content = content[:MAX_PREVIEW_BYTES]
                break
        response.close()

        soup = BeautifulSoup(content, 'html.parser')
        # print(f"DEBUG SOUP: {soup.prettify()}")
        

        
        data = {
            'url': url,
            'title': None,
            'description': None,
            'image_url': None,
            'site_name': None
        }
        
        # Helper to get content from meta tag
        def get_meta(property_name):
            tag = soup.find('meta', attrs={'property': property_name})
            if not tag:
                tag = soup.find('meta', attrs={'name': property_name})
            return tag.get('content') if tag else None
            
        data['title'] = get_meta('og:title') or (soup.title.string if soup.title else None) or url
        data['description'] = get_meta('og:description') or get_meta('description')
        data['image_url'] = get_meta('og:image')
        data['site_name'] = get_meta('og:site_name')
        
        # Basic validation: If no title, it's probably not worth previewing or just show URL
        if not data['title']:
            data['title'] = url

        return data
        
    except Exception as e:
        logger.warning("Error fetching OG data for %s: %s", url, e)
        return None
