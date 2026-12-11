"""
Request-scoped delete mode for AzureBlobStorage.

``strict`` (default): storage errors propagate. When the overlay delete view is
active it collects the failures in a list and rolls back instead of logging.

``tolerant``: used while a parent object (TestCase, TestPlan, ...) is deleted.
Storage errors are logged as leftover blobs and swallowed so the parent delete
can finish.
"""

import logging
from contextlib import contextmanager
from contextvars import ContextVar

STRICT = "strict"
TOLERANT = "tolerant"

_MODE = ContextVar("lumin8_delete_mode", default=STRICT)
_FAILURES = ContextVar("lumin8_delete_failures", default=None)

leftover_logger = logging.getLogger("lumin8_storage.leftover")


def current_mode():
    return _MODE.get()


@contextmanager
def tolerant():
    token = _MODE.set(TOLERANT)
    try:
        yield
    finally:
        _MODE.reset(token)


@contextmanager
def strict_tracking():
    """
    Yields the list of blob names whose storage call failed inside the block.
    """
    failures = []
    mode_token = _MODE.set(STRICT)
    failures_token = _FAILURES.set(failures)
    try:
        yield failures
    finally:
        _FAILURES.reset(failures_token)
        _MODE.reset(mode_token)


def swallow_unavailable(name, untracked_is_leftover=False):
    """
    Decide what ``exists()``/``delete()`` do when Azure is unavailable for blob
    ``name``. Returns True when the error must be swallowed (tolerant mode: the
    blob is logged as a leftover). Otherwise the caller re-raises; the failure is
    recorded for ``strict_tracking()`` if active, or, when
    ``untracked_is_leftover``, logged as a leftover because upstream will swallow
    the error and delete the row anyway (e.g. RPC Attachment.remove_attachment).
    """
    if current_mode() == TOLERANT:
        log_leftover(name, "storage unavailable")
        return True

    failures = _FAILURES.get()
    if failures is not None:
        # the overlay delete view rolls the transaction back: nothing is left over
        failures.append(name)
    elif untracked_is_leftover:
        log_leftover(name, "storage unavailable")
    return False


def log_leftover(name, reason):
    leftover_logger.error("leftover blob: %s (%s)", name, reason)
