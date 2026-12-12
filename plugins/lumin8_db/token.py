"""
Entra access tokens for Azure Database for PostgreSQL.

One provider per credential, shared by the whole process. Tokens are cached
until shortly before they expire; the token itself is never logged.
"""

import os
import threading
import time

from django.db import OperationalError

SCOPE = "https://ossrdbms-aad.database.windows.net/.default"
# ask for a new token this long before the cached one expires (seconds)
REFRESH_MARGIN = 300


def make_credential(mode, client_id):
    """Build the Azure credential for ``mode`` (imported lazily: heavy)."""
    # pylint: disable=import-outside-toplevel
    from azure.identity import (
        DefaultAzureCredential,
        ManagedIdentityCredential,
        WorkloadIdentityCredential,
    )

    options = {"client_id": client_id} if client_id else {}
    if mode == "default":
        # developer machines: az login, environment variables, ... The chain
        # names its managed-identity option differently from the single
        # credentials below.
        chain = {"managed_identity_client_id": client_id} if client_id else {}
        return DefaultAzureCredential(**chain)
    if os.environ.get("AZURE_FEDERATED_TOKEN_FILE"):
        # AKS workload identity
        return WorkloadIdentityCredential(**options)
    return ManagedIdentityCredential(**options)


class TokenProvider:  # pylint: disable=too-few-public-methods
    """Caches one Entra token and refreshes it before it expires."""

    def __init__(self, credential_factory, clock=time.time):
        self._credential_factory = credential_factory
        self._clock = clock
        self._lock = threading.Lock()
        self._credential = None
        self._token = None
        self._expires_on = 0.0

    def get(self):
        """Return a token that is valid for at least REFRESH_MARGIN seconds."""
        with self._lock:
            if self._token and self._clock() < self._expires_on - REFRESH_MARGIN:
                return self._token
            try:
                if self._credential is None:
                    self._credential = self._credential_factory()
                access = self._credential.get_token(SCOPE)
            except Exception as err:  # pylint: disable=broad-exception-caught
                # Azure's errors can quote request details; keep only the type
                # and message Azure gave, which never contain the token.
                raise OperationalError(
                    "could not get a Microsoft Entra token for the database: "
                    f"{type(err).__name__}: {err}"
                ) from err
            self._token = access.token
            self._expires_on = float(access.expires_on)
            return self._token


_providers = {}
_providers_lock = threading.Lock()


def provider_for(mode, client_id):
    """The shared provider for this credential setting."""
    key = (mode, client_id)
    with _providers_lock:
        if key not in _providers:
            _providers[key] = TokenProvider(lambda: make_credential(mode, client_id))
        return _providers[key]
