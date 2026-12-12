"""
Settings for the Entra database sign-in overlay.

Off unless ``LUMIN8_DB_AUTH`` is ``managed_identity`` or ``default``; then
``apply()`` points the default database at ``lumin8_db.postgresql``.
"""

from django.core.exceptions import ImproperlyConfigured

ENGINE = "lumin8_db.postgresql"
MODES = ("password", "managed_identity", "default")


def apply(settings, environ):
    """Wire the Entra token backend into ``settings`` (a settings namespace)."""
    mode = (environ.get("LUMIN8_DB_AUTH") or "password").strip().lower()
    if mode not in MODES:
        raise ImproperlyConfigured(
            f"LUMIN8_DB_AUTH must be one of {', '.join(MODES)}, not {mode!r}"
        )
    if mode == "password":
        return

    database = settings["DATABASES"]["default"]
    if "postgresql" not in database["ENGINE"] and database["ENGINE"] != ENGINE:
        raise ImproperlyConfigured(
            "LUMIN8_DB_AUTH needs KIWI_DB_ENGINE=django.db.backends.postgresql"
        )
    if not database["USER"] or database["USER"] == "kiwi":
        # "kiwi" is the stock default; with Entra the user is the managed
        # identity's name, so the default is almost certainly a mistake.
        raise ImproperlyConfigured(
            "LUMIN8_DB_AUTH needs KIWI_DB_USER set to the Entra principal "
            "(the managed identity name) that is a database role"
        )

    database["ENGINE"] = ENGINE
    database["PASSWORD"] = ""
    # Azure PostgreSQL refuses unencrypted connections; do not allow downgrade.
    database["OPTIONS"].setdefault("sslmode", "require")
    database["LUMIN8_ENTRA"] = {
        "mode": mode,
        "client_id": (environ.get("LUMIN8_DB_MANAGED_IDENTITY_CLIENT_ID") or "")
        or None,
    }
