"""
Parse and validate Azure Blob Storage settings from environment variables.

``apply()`` is the only entry point used by ``plugins/tcms_settings_dir/lumin8_azure_storage.py``.
This module must not import Django models: it runs while settings are loading.
"""

import base64
import ipaddress
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

ENV_PREFIX = "KIWI_AZURE_STORAGE_"
BACKEND = "lumin8_storage.storage.AzureBlobStorage"
MIDDLEWARE = "lumin8_storage.middleware.StorageUnavailableMiddleware"
URLCONF = "lumin8_storage.urls"
APP = "lumin8_storage"

ACCOUNT_NAME_RE = re.compile(r"^[a-z0-9]{3,24}$")
CONTAINER_RE = re.compile(r"^[a-z0-9](?!.*--)[a-z0-9-]{1,61}[a-z0-9]$")
GUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

SECRET_FIELDS = ("account_key", "connection_string")
TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off"}


@dataclass(frozen=True, repr=False)
class StorageConfig:  # pylint: disable=too-many-instance-attributes
    active: bool
    auth: str
    account_name: str
    container: str
    account_key: str | None = None
    connection_string: str | None = None
    managed_identity_client_id: str | None = None
    prefix: str = ""
    endpoint: str | None = None
    audience: str | None = None
    connect_timeout: int = 5
    read_timeout: int = 20
    startup_probe: bool = True

    def __repr__(self):
        parts = []
        for field_name in self.__dataclass_fields__:  # pylint: disable=no-member
            value = getattr(self, field_name)
            if field_name in SECRET_FIELDS and value:
                value = "***"
            parts.append(f"{field_name}={value!r}")
        return f"StorageConfig({', '.join(parts)})"

    __str__ = __repr__


def _value(environ, key):
    value = environ.get(key)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _secret(environ, key):
    """
    Same rules as ``tcms.utils.secrets.get_secret``: the value is either the
    secret itself or an absolute path to a file that contains it (Docker secrets).
    Reads from ``environ`` instead of ``os.environ`` so it can be tested.
    """
    value = _value(environ, key)
    if value and value.startswith("/") and os.path.isfile(value):
        with open(value, "r", encoding="utf-8") as secret_file:
            return secret_file.read().strip() or None
    return value


def _bool(environ, key, default):
    value = _value(environ, key)
    if value is None:
        return default
    if value.lower() in TRUE_VALUES:
        return True
    if value.lower() in FALSE_VALUES:
        return False
    raise ImproperlyConfigured(f"{key} must be true or false")


def _positive_int(environ, key, default):
    value = _value(environ, key)
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number <= 0:
        raise ImproperlyConfigured(f"{key} must be a positive whole number of seconds")
    return number


def _is_loopback(host):
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _check_url(label, url, allow_http):
    """
    ``url`` must be http(s) with a host; plain http only for loopback hosts or
    with ALLOW_HTTP. ``label`` names the variable in the error, never the value.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ImproperlyConfigured(f"{label} must be a full http(s):// URL")
    if parts.scheme == "http" and not (allow_http or _is_loopback(parts.hostname)):
        raise ImproperlyConfigured(
            f"{label} must use https:// "
            f"(set {ENV_PREFIX}ALLOW_HTTP=true for emulators)"
        )


def _parse_connection_string(connection_string, allow_http):
    """
    Return the connection string's settings with upper-case keys (the SDK reads
    keys case-insensitively). Endpoints in it obey the same https rule as
    ``KIWI_AZURE_STORAGE_ENDPOINT``.
    """
    key = f"{ENV_PREFIX}CONNECTION_STRING"
    parts = {}
    for item in connection_string.split(";"):
        if "=" in item:
            name, value = item.split("=", 1)
            parts[name.strip().upper()] = value.strip()
    if not parts.get("ACCOUNTNAME") or not parts.get("ACCOUNTKEY"):
        raise ImproperlyConfigured(f"{key} must contain AccountName= and AccountKey=")

    endpoints = {
        "BLOBENDPOINT": "BlobEndpoint",
        "BLOBSECONDARYENDPOINT": "BlobSecondaryEndpoint",
    }
    if any(name in parts for name in endpoints):
        for name, label in endpoints.items():
            if name in parts:
                _check_url(f"{key} {label}", parts[name], allow_http)
    else:
        # without BlobEndpoint the SDK builds the URL from this protocol
        protocol = parts.get("DEFAULTENDPOINTSPROTOCOL", "https").lower()
        if protocol not in ("https", "http") or (protocol == "http" and not allow_http):
            raise ImproperlyConfigured(
                f"{key} DefaultEndpointsProtocol must be https "
                f"(set {ENV_PREFIX}ALLOW_HTTP=true for emulators)"
            )
    return parts


def _file_storage(environ):
    mode = (_value(environ, "KIWI_FILE_STORAGE") or "local").lower()
    if mode not in ("local", "azure"):
        raise ImproperlyConfigured("KIWI_FILE_STORAGE must be 'local' or 'azure'")
    return mode


def _azure_variables(environ):
    """
    Names (never values) of the non-empty ``KIWI_AZURE_STORAGE_*`` variables.
    """
    return sorted(
        key for key in environ if key.startswith(ENV_PREFIX) and _value(environ, key)
    )


def _required_when(mode, present):
    """
    The end of a "<VARIABLE> is required ..." message: names what made the
    variable necessary.
    """
    if mode == "azure":
        return "when KIWI_FILE_STORAGE=azure"
    return (
        f"when any {ENV_PREFIX}* variable is set, even with KIWI_FILE_STORAGE=local "
        f"(found: {', '.join(present)})"
    )


def _endpoint(environ, allow_http):
    key = f"{ENV_PREFIX}ENDPOINT"
    endpoint = _value(environ, key)
    if endpoint is None:
        return None
    if _value(environ, f"{ENV_PREFIX}CONNECTION_STRING"):
        raise ImproperlyConfigured(
            f"{key} cannot be used with {ENV_PREFIX}CONNECTION_STRING "
            "(put BlobEndpoint= in the connection string instead)"
        )
    _check_url(key, endpoint, allow_http)
    return endpoint.rstrip("/")


def _prefix(environ):
    key = f"{ENV_PREFIX}PREFIX"
    prefix = _value(environ, key)
    if prefix is None:
        return ""
    if prefix.startswith("/") or "\\" in prefix or ".." in prefix.split("/"):
        raise ImproperlyConfigured(
            f"{key} must be a relative path without '..' or backslashes"
        )
    prefix = prefix.strip("/")
    return f"{prefix}/" if prefix else ""


def _credentials(environ, auth, allow_http, required_when):
    """
    Returns (account_name, account_key, connection_string).
    """
    connection_string = _secret(environ, f"{ENV_PREFIX}CONNECTION_STRING")
    account_name = _value(environ, f"{ENV_PREFIX}ACCOUNT_NAME")
    account_key = _secret(environ, f"{ENV_PREFIX}ACCOUNT_KEY")

    if connection_string:
        if auth != "account_key":
            raise ImproperlyConfigured(
                f"{ENV_PREFIX}CONNECTION_STRING can only be used with "
                f"{ENV_PREFIX}AUTH=account_key"
            )
        parts = _parse_connection_string(connection_string, allow_http)
        account_name = account_name or parts["ACCOUNTNAME"]

    if not account_name:
        raise ImproperlyConfigured(
            f"{ENV_PREFIX}ACCOUNT_NAME is required {required_when}"
        )
    if not ACCOUNT_NAME_RE.match(account_name):
        raise ImproperlyConfigured(
            f"{ENV_PREFIX}ACCOUNT_NAME must be 3-24 lowercase letters or digits"
        )

    if auth == "account_key" and not connection_string:
        if not account_key:
            raise ImproperlyConfigured(
                f"{ENV_PREFIX}ACCOUNT_KEY is required when {ENV_PREFIX}AUTH=account_key"
            )
        try:
            base64.b64decode(account_key, validate=True)
        except ValueError as err:
            raise ImproperlyConfigured(
                f"{ENV_PREFIX}ACCOUNT_KEY is not valid base64"
            ) from err

    if auth == "managed_identity":
        account_key = None

    return account_name, account_key, connection_string


def load(environ):
    """
    Build a StorageConfig from ``environ`` or return None when no
    ``KIWI_AZURE_STORAGE_*`` variable is set. Raises ImproperlyConfigured
    naming the offending variable (never its value).
    """
    mode = _file_storage(environ)
    present = _azure_variables(environ)
    required_when = _required_when(mode, present)

    if not present:
        if mode == "azure":
            raise ImproperlyConfigured(
                f"{ENV_PREFIX}CONTAINER is required {required_when}"
            )
        return None

    auth = (_value(environ, f"{ENV_PREFIX}AUTH") or "account_key").lower()
    if auth not in ("account_key", "managed_identity"):
        raise ImproperlyConfigured(
            f"{ENV_PREFIX}AUTH must be 'account_key' or 'managed_identity'"
        )

    container = _value(environ, f"{ENV_PREFIX}CONTAINER")
    if not container:
        raise ImproperlyConfigured(f"{ENV_PREFIX}CONTAINER is required {required_when}")
    if not CONTAINER_RE.match(container):
        raise ImproperlyConfigured(
            f"{ENV_PREFIX}CONTAINER must be 3-63 lowercase letters, digits or "
            "single hyphens"
        )

    allow_http = _bool(environ, f"{ENV_PREFIX}ALLOW_HTTP", False)
    account_name, account_key, connection_string = _credentials(
        environ, auth, allow_http, required_when
    )

    client_id = _value(environ, f"{ENV_PREFIX}MANAGED_IDENTITY_CLIENT_ID")
    if client_id and not GUID_RE.match(client_id):
        raise ImproperlyConfigured(
            f"{ENV_PREFIX}MANAGED_IDENTITY_CLIENT_ID must be a GUID"
        )

    return StorageConfig(
        active=mode == "azure",
        auth=auth,
        account_name=account_name,
        container=container,
        account_key=account_key,
        connection_string=connection_string,
        managed_identity_client_id=client_id,
        prefix=_prefix(environ),
        endpoint=_endpoint(environ, allow_http),
        audience=_value(environ, f"{ENV_PREFIX}AUDIENCE"),
        connect_timeout=_positive_int(environ, f"{ENV_PREFIX}CONNECT_TIMEOUT", 5),
        read_timeout=_positive_int(environ, f"{ENV_PREFIX}READ_TIMEOUT", 20),
        startup_probe=_bool(environ, f"{ENV_PREFIX}STARTUP_PROBE", True),
    )


def apply(scope, environ):
    """
    Rewire Django settings in ``scope`` (a settings module's globals()).

    * no Azure variables, local storage -> no change at all
    * Azure variables, local storage   -> overlay app loaded (commands only)
    * Azure variables, azure storage   -> storage backend, middleware and urlconf
    """
    config = load(environ)
    if config is None:
        return

    installed_apps = list(scope["INSTALLED_APPS"])
    if APP not in installed_apps:
        installed_apps.append(APP)
    scope["INSTALLED_APPS"] = installed_apps
    scope["LUMIN8_AZURE_STORAGE"] = config

    if not config.active:
        return

    storages = dict(scope["STORAGES"])
    storages["default"] = {"BACKEND": BACKEND}
    scope["STORAGES"] = storages

    middleware = list(scope["MIDDLEWARE"])
    if MIDDLEWARE not in middleware:
        middleware.append(MIDDLEWARE)
    scope["MIDDLEWARE"] = middleware

    scope["ROOT_URLCONF"] = URLCONF
