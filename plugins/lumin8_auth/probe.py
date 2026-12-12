"""
Is platform sign-in (Easy Auth) really in front of the app? (FR-002, research R2)

``GET {LUMIN8_AUTH_PUBLIC_URL}/.auth/login/aad`` without following redirects. It is on
only for a 302 to ``https://login.microsoftonline.com/{tenant}/``. The target is the
configured public URL, never the request's Host header. Results are cached per process:
300 s when on, 30 s when off or on error.
"""

import logging
import threading
import time

import requests

from lumin8_auth.conf import current

logger = logging.getLogger("lumin8_auth")

ON_TTL = 300
OFF_TTL = 30
LOG_INTERVAL = 30
TIMEOUT = 3

_lock = threading.Lock()  # guards the log throttle and reset
_refresh_lock = threading.Lock()  # one thread probes at a time
_state = {"result": None, "expires_at": 0.0, "status": "not probed", "logged_at": None}


def _probe(config):
    url = f"{config.public_url}/.auth/login/aad"
    try:
        response = requests.get(url, allow_redirects=False, timeout=TIMEOUT)
    except requests.Timeout:
        return False, "timeout"
    except requests.RequestException as err:
        return False, type(err).__name__
    location = response.headers.get("Location", "")
    expected = f"https://login.microsoftonline.com/{config.tenant_id}/"
    if response.status_code == 302 and location.lower().startswith(expected.lower()):
        return True, "302 ok"
    if response.status_code == 302:
        return False, "302 elsewhere"
    return False, str(response.status_code)


def is_platform_auth_on():
    config = current()
    if not config.public_url or not config.tenant_id:
        _state["status"] = "not configured"
        return False
    now = time.monotonic()
    if _state["result"] is not None and now < _state["expires_at"]:
        return _state["result"]
    stale = _state["result"]
    # One thread refreshes; the others keep using the last answer. With nothing to
    # serve yet, wait for the first probe. A manual acquire is needed for blocking=False.
    if not _refresh_lock.acquire(  # pylint: disable=consider-using-with
        blocking=stale is None
    ):
        return stale
    try:
        now = time.monotonic()
        if _state["result"] is not None and now < _state["expires_at"]:
            return _state["result"]
        result, status = _probe(config)
        _state["result"] = result
        _state["status"] = status
        _state["expires_at"] = time.monotonic() + (ON_TTL if result else OFF_TTL)
        return result
    finally:
        _refresh_lock.release()


def last_status():
    return _state["status"]


def log_untrusted():
    """The ERROR line in contracts/configuration.md, at most once per 30 s per process."""
    now = time.monotonic()
    with _lock:
        if _state["logged_at"] is not None and now - _state["logged_at"] < LOG_INTERVAL:
            return
        _state["logged_at"] = now
    logger.error(
        "lumin8_auth: platform sign-in not detected at %s/.auth/login/aad (%s); "
        "admitting nobody",
        current().public_url,
        _state["status"],
    )


def reset():
    with _lock:
        _state["result"] = None
        _state["expires_at"] = 0.0
        _state["status"] = "not probed"
        _state["logged_at"] = None
