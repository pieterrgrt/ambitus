"""Fetching web pages for discovery, politely and safely.

- Only http(s), and never internal addresses (unless the operator allows it
  for their own Miniflux): users enter URLs that the server then fetches.
- Careers pages are only read when robots.txt allows it.
"""

import ipaddress
import json
import socket
import urllib.error
import urllib.request
import urllib.robotparser
from functools import lru_cache
from urllib.parse import urlsplit

from django.conf import settings

MAX_BYTES = 3 * 1024 * 1024
TIMEOUT = 20


class FetchError(Exception):
    """args[0] is a short reason that can be shown to the user."""


def user_agent():
    return f"Ambitus/1.0 (persoonlijke vacaturezoeker; +{settings.AMBITUS_BASE_URL})"


def check_url(url, allow_private=False):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("ongeldig adres")
    if allow_private:
        return
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
    except socket.gaierror:
        raise FetchError("adres niet gevonden")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise FetchError("intern adres, niet toegestaan")


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private):
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.allow_private)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url, headers=None, allow_private=False):
    """GET a URL and return (final_url, text)."""
    check_url(url, allow_private)
    opener = urllib.request.build_opener(_SafeRedirects(allow_private))
    request = urllib.request.Request(url, headers={"User-Agent": user_agent(), **(headers or {})})
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            body = response.read(MAX_BYTES + 1)
            charset = response.headers.get_content_charset() or "utf-8"
            final_url = response.geturl()
    except urllib.error.HTTPError as error:
        raise FetchError(f"HTTP {error.code}")
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise FetchError(f"niet bereikbaar ({getattr(error, 'reason', error)})"[:120])
    if len(body) > MAX_BYTES:
        raise FetchError("pagina te groot")
    return final_url, body.decode(charset, errors="replace")


def get_json(url, headers=None, allow_private=False):
    _final, text = get(url, {"Accept": "application/json", **(headers or {})}, allow_private)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise FetchError("geen geldige JSON")


@lru_cache(maxsize=256)
def _robots(origin):
    parser = urllib.robotparser.RobotFileParser()
    try:
        _final, text = get(f"{origin}/robots.txt")
    except FetchError as error:
        # No robots.txt (404) means everything is allowed; anything else: be careful.
        parser.parse([] if "HTTP 404" in str(error) or "HTTP 410" in str(error) else ["User-agent: *", "Disallow: /"])
        return parser
    parser.parse(text.splitlines())
    return parser


def robots_allows(url):
    parts = urlsplit(url)
    return _robots(f"{parts.scheme}://{parts.netloc}").can_fetch(user_agent(), url)
