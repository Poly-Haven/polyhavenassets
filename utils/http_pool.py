"""One shared requests.Session for the add-on's bulk features: keep-alive connection pool, gzip, REQ_HEADERS.

A new TLS connection per request is what makes a full /files sweep take ~47 s; one pooled session takes ~2.5 s.
requests is bundled with Blender's Python (urllib3 1.26 in 4.5, 2.x later), so nothing here needs installing.
"""

import logging
import threading

import bpy
import requests
from requests.adapters import HTTPAdapter

from .. import __package__ as base_package
from ..constants import REQ_HEADERS

log = logging.getLogger(__name__)

POOL_SIZE = 16
API_TIMEOUT = (10, 30)  # (connect, read) seconds for API calls

_lock = threading.Lock()
_session = None


def verify_ssl():
    """The add-on's "disable SSL verification" preference, inverted. True when it cannot be read."""
    try:
        return not bpy.context.preferences.addons[base_package].preferences.disable_ssl_verify
    except Exception:
        return True


def _make_session():
    session = requests.Session()
    session.headers.update(REQ_HEADERS)  # the add-on's User-Agent plus requests' gzip/deflate Accept-Encoding
    adapter = HTTPAdapter(pool_connections=POOL_SIZE, pool_maxsize=POOL_SIZE, max_retries=0)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def get_session():
    """The shared session (created on first use). Safe to call from any thread."""
    global _session
    with _lock:
        if _session is None:
            _session = _make_session()
        _session.verify = verify_ssl()
        return _session


def close_session():
    """Drop the shared session and its open connections (e.g. on unregister). A new one is made on next use."""
    global _session
    with _lock:
        session, _session = _session, None
    if session is not None:
        session.close()


def get(url, **kwargs):
    """GET through the shared session with the API timeout unless one is given."""
    kwargs.setdefault("timeout", API_TIMEOUT)
    return get_session().get(url, **kwargs)


def get_json(url, **kwargs):
    """GET and decode JSON; raises requests.HTTPError for a non-2xx status."""
    res = get(url, **kwargs)
    res.raise_for_status()
    return res.json()
