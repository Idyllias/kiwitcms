"""
Access events (FR-026, research R13): one line per event on the ``lumin8_auth.audit``
logger, collected from stdout by the container platform.

    event=<name> actor=<username|oid|-> target=<...|-> ip=<...|-> key=value ...

Never pass tokens, passwords, the principal blob or Graph response bodies: keys with
such names are dropped.
"""

import logging

logger = logging.getLogger("lumin8_auth.audit")

EVENTS = frozenset(
    {
        "signin",
        "signin_refused",
        "identity_untrusted",
        "invite_sent",
        "invite_accepted",
        "invite_cancelled",
        "invite_expired",
        "invite_resent",
        "groups_changed",
        "access_removed",
        "access_restored",
        "sa_created",
        "sa_rotated",
        "sa_disabled",
        "sa_enabled",
        "sa_deleted",
        "api_login",
        "api_login_refused",
        "api_address_blocked",
        "bootstrap_admin_linked",
        "last_admin_protected",
    }
)

FORBIDDEN_KEYS = ("password", "token", "principal", "authorization", "secret")


def _name(value):
    if value is None or value == "":
        return "-"
    username = getattr(value, "username", None)
    if username is not None:
        return username
    return str(value)


def _escape_controls(text):
    """Escape line breaks and other control characters so one event stays one line."""
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in text
    )


def _quote(value):
    text = _escape_controls(_name(value))
    if any(char.isspace() for char in text) or '"' in text or "=" in text:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


def audit(event, *, actor=None, target=None, ip=None, **detail):
    assert event in EVENTS, f"unknown audit event {event}"
    parts = [
        f"event={event}",
        f"actor={_quote(actor)}",
        f"target={_quote(target)}",
        f"ip={_quote(ip)}",
    ]
    for key, value in detail.items():
        if any(word in key.lower() for word in FORBIDDEN_KEYS):
            continue
        if isinstance(value, (list, tuple, set, frozenset)):
            value = ",".join(sorted(_name(item) for item in value)) or "-"
        parts.append(f"{key}={_quote(value)}")
    logger.info(" ".join(parts))
