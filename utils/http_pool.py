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


_verify = True  # the SSL preference as last read on the main thread


def _read_verify_pref():
    try:
        return not bpy.context.preferences.addons[base_package].preferences.disable_ssl_verify
    except Exception:
        return True


def refresh_verify():
    """MAIN THREAD ONLY: read the "disable SSL verification" preference and keep it for worker threads, which must
    never touch bpy (reading bpy.context off the main thread can crash Blender when it quits). Returns the value."""
    global _verify
    _verify = _read_verify_pref()
    return _verify


def verify_ssl():
    """Whether to verify certificates: the preference as last read by refresh_verify(), True until then."""
    return _verify


def _make_session():
    session = requests.Session()
    session.headers.update(REQ_HEADERS)  # the add-on's User-Agent plus requests' gzip/deflate Accept-Encoding
    adapter = HTTPAdapter(pool_connections=POOL_SIZE, pool_maxsize=POOL_SIZE, max_retries=0)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def get_session(verify=None):
    """The shared session (created on first use). Safe to call from any thread.

    verify: pass the SSL setting explicitly (read it with refresh_verify() on the main thread). When omitted, the
    main thread re-reads the preference and any other thread uses the value from the last refresh_verify() call
    (True before the first), so worker threads never touch bpy.
    """
    global _session, _verify
    if verify is None:
        verify = refresh_verify() if threading.current_thread() is threading.main_thread() else _verify
    else:
        _verify = bool(verify)
    with _lock:
        if _session is None:
            _session = _make_session()
        _session.verify = verify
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
