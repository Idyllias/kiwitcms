"""
Parse and validate the lumin8_auth settings from environment variables.

``apply()`` is the only settings entry point; it is called from
``plugins/tcms_settings_dir/lumin8_auth.py`` (product settings) and from the overlay's
own test and devel settings. Everything else reads the configuration through
``current()``.

This module must not import Django models: it runs while settings are loading.
Errors name the variable, never its value.
"""

import os
import threading
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

MODES = ("off", "entra", "dev")

MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"
ENTRA_BACKEND = "lumin8_auth.backends.EntraBackend"
SERVICE_ACCOUNT_BACKEND = "lumin8_auth.backends.ServiceAccountBackend"
AUTH_MIDDLEWARE = "django.contrib.auth.middleware.AuthenticationMiddleware"
IDENTITY_MIDDLEWARE = "lumin8_auth.middleware.IdentityMiddleware"

DEFAULT_API_PATHS = "/json-rpc/,/xml-rpc/"
DEFAULT_GRAPH_CLIENT = "lumin8_auth.graph.GraphClient"
RESERVED_PREFIXES = ("/accounts/", "/admin/", "/lumin8_auth/")


@dataclass(frozen=True)
class AuthConfig:  # pylint: disable=too-many-instance-attributes
    mode: str = "off"
    tenant_id: str | None = None
    public_url: str | None = None
    bootstrap_oid: str | None = None
    bootstrap_username: str | None = None
    proxy_hops: int = 1
    api_paths: tuple = ("/json-rpc/", "/xml-rpc/")
    graph_mi_client_id: str | None = None
    graph_client: str = DEFAULT_GRAPH_CLIENT
    dev_email: str | None = None
    dev_groups: tuple = ("Tester",)
    production_build: bool = False

    @property
    def active(self):
        return self.mode != "off"


def _value(environ, key):
    value = environ.get(key)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _guid(environ, key):
    value = _value(environ, key)
    if value is None:
        return None
    try:
        return str(uuid.UUID(value)).lower()
    except ValueError:
        raise ImproperlyConfigured(f"{key} must be a GUID") from None


def _public_url(environ):
    key = "LUMIN8_AUTH_PUBLIC_URL"
    value = _value(environ, key)
    if value is None:
        return None
    try:
        parts = urlsplit(value)
        valid = (
            parts.scheme == "https"
            and bool(parts.hostname)
            and parts.path in ("", "/")
            and not parts.query
            and not parts.fragment
            and parts.username is None
            and parts.password is None
        )
    except ValueError:
        valid = False
    if not valid:
        raise ImproperlyConfigured(f"{key} must be an https:// origin without a path")
    return value.rstrip("/")


def _proxy_hops(environ):
    key = "LUMIN8_AUTH_TRUSTED_PROXY_HOPS"
    value = _value(environ, key)
    if value is None:
        return 1
    try:
        hops = int(value)
    except ValueError:
        hops = -1
    if not 0 <= hops <= 5:
        raise ImproperlyConfigured(f"{key} must be an integer 0-5")
    return hops


def _api_paths(environ):
    key = "LUMIN8_AUTH_API_PATHS"
    raw = environ.get(key)
    if raw is None or not raw.strip():
        raw = DEFAULT_API_PATHS
    paths = tuple(item.strip() for item in raw.split(","))
    for path in paths:
        if (
            not path
            or path == "/"
            or not path.startswith("/")
            or not path.endswith("/")
            or path.startswith(RESERVED_PREFIXES)
        ):
            raise ImproperlyConfigured(
                f"{key} entries must start and end with / and must not be /, empty, "
                "or under /accounts/, /admin/ or /lumin8_auth/"
            )
    return paths


def _list(environ, key, default):
    value = _value(environ, key)
    if value is None:
        return default
    return tuple(item.strip() for item in value.split(",") if item.strip()) or default


def load(environ, debug):
    """
    Build an ``AuthConfig`` from ``environ``. Raises ``ImproperlyConfigured`` with the
    messages in contracts/configuration.md.
    """
    mode = (_value(environ, "LUMIN8_AUTH_MODE") or "off").lower()
    if mode not in MODES:
        raise ImproperlyConfigured("LUMIN8_AUTH_MODE must be one of off, entra, dev")

    production_build = _value(environ, "LUMIN8_PRODUCTION_BUILD") == "1"
    if mode == "dev" and (production_build or not debug):
        raise ImproperlyConfigured(
            "LUMIN8_AUTH_MODE=dev is not allowed in a production build"
        )

    tenant_id = _guid(environ, "LUMIN8_ENTRA_TENANT_ID")
    public_url = _public_url(environ)
    if mode == "entra":
        if tenant_id is None:
            raise ImproperlyConfigured(
                "LUMIN8_ENTRA_TENANT_ID is required when LUMIN8_AUTH_MODE=entra"
            )
        if public_url is None:
            raise ImproperlyConfigured(
                "LUMIN8_AUTH_PUBLIC_URL is required when LUMIN8_AUTH_MODE=entra"
            )

    dev_email = _value(environ, "LUMIN8_DEV_USER_EMAIL")
    if mode == "dev" and dev_email is None:
        raise ImproperlyConfigured(
            "LUMIN8_DEV_USER_EMAIL is required when LUMIN8_AUTH_MODE=dev"
        )

    return AuthConfig(
        mode=mode,
        tenant_id=tenant_id,
        public_url=public_url,
        bootstrap_oid=_guid(environ, "LUMIN8_BOOTSTRAP_ADMIN_OID"),
        bootstrap_username=_value(environ, "LUMIN8_BOOTSTRAP_ADMIN_USERNAME"),
        proxy_hops=_proxy_hops(environ),
        api_paths=_api_paths(environ),
        graph_mi_client_id=_value(environ, "LUMIN8_GRAPH_MANAGED_IDENTITY_CLIENT_ID"),
        graph_client=_value(environ, "LUMIN8_GRAPH_CLIENT") or DEFAULT_GRAPH_CLIENT,
        dev_email=dev_email.lower() if dev_email else None,
        dev_groups=_list(environ, "LUMIN8_DEV_USER_GROUPS", ("Tester",)),
        production_build=production_build,
    )


def _backends(current_backends):
    backends = list(current_backends)
    if ENTRA_BACKEND in backends:
        return backends  # already applied
    if MODEL_BACKEND not in backends:
        raise ImproperlyConfigured(
            "AUTHENTICATION_BACKENDS must contain "
            "django.contrib.auth.backends.ModelBackend for LUMIN8_AUTH_MODE=entra or dev"
        )
    index = backends.index(MODEL_BACKEND)
    return (
        backends[:index]
        + [ENTRA_BACKEND, SERVICE_ACCOUNT_BACKEND]
        + backends[index + 1 :]
    )


def _middleware(current_middleware):
    middleware = list(current_middleware)
    if IDENTITY_MIDDLEWARE in middleware:
        return middleware  # already applied
    if AUTH_MIDDLEWARE not in middleware:
        raise ImproperlyConfigured(
            f"MIDDLEWARE must contain {AUTH_MIDDLEWARE} for LUMIN8_AUTH_MODE=entra or dev"
        )
    index = middleware.index(AUTH_MIDDLEWARE)
    return middleware[: index + 1] + [IDENTITY_MIDDLEWARE] + middleware[index + 1 :]


def apply(scope, environ):
    """
    Configure the settings module ``scope`` (its ``globals()``) from ``environ``.

    Mode ``off`` only records the configuration. Modes ``entra`` and ``dev`` turn off
    self-registration, swap ``ModelBackend`` for the overlay backends and add the
    identity middleware. Calling it twice changes nothing more.
    """
    config = load(environ, scope.get("DEBUG", False))
    scope["LUMIN8_AUTH"] = config
    if not config.active:
        return config

    scope["REGISTRATION_ENABLED"] = False
    scope["AUTHENTICATION_BACKENDS"] = _backends(
        scope.get("AUTHENTICATION_BACKENDS", [])
    )
    scope["MIDDLEWARE"] = _middleware(scope.get("MIDDLEWARE", []))
    return config


_CACHE = {}
_CACHE_LOCK = threading.Lock()


def current():
    """
    The configuration in effect. ``settings.LUMIN8_AUTH`` when the settings glue ran
    (so ``override_settings`` works in tests), otherwise loaded once per process from
    ``os.environ`` (for example under upstream ``tcms.settings.test``).
    """
    from django.conf import settings  # pylint: disable=import-outside-toplevel

    config = getattr(settings, "LUMIN8_AUTH", None)
    if config is not None:
        return config
    with _CACHE_LOCK:
        if "config" not in _CACHE:
            _CACHE["config"] = load(os.environ, settings.DEBUG)
        return _CACHE["config"]
