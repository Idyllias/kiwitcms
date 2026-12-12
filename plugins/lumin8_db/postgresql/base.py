"""
Django PostgreSQL backend that uses a Microsoft Entra token as the password.

Selected by ``DATABASES["default"]["ENGINE"] = "lumin8_db.postgresql"``. It only
adds the token; everything else is Django's own PostgreSQL backend.
"""

from django.core.exceptions import ImproperlyConfigured
from django.db.backends.postgresql import base

from lumin8_db import token


class DatabaseWrapper(base.DatabaseWrapper):
    """Django's PostgreSQL wrapper with a fresh Entra token per connection."""

    def __init__(self, settings_dict, alias="default"):
        entra = settings_dict.get("LUMIN8_ENTRA")
        if not entra:
            raise ImproperlyConfigured(
                "lumin8_db.postgresql is only for LUMIN8_DB_AUTH; "
                "use django.db.backends.postgresql instead"
            )
        if settings_dict.get("OPTIONS", {}).get("pool"):
            # the pool would reuse connections opened with an expired token
            raise ImproperlyConfigured(
                "OPTIONS['pool'] cannot be used with LUMIN8_DB_AUTH"
            )
        super().__init__(settings_dict, alias)

    def get_connection_params(self):
        params = super().get_connection_params()
        entra = self.settings_dict["LUMIN8_ENTRA"]
        params["password"] = token.provider_for(
            entra["mode"], entra.get("client_id")
        ).get()
        return params
