import logging

from django.apps import AppConfig
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger("lumin8_storage")


def startup_probe(config):
    """
    Check the container once at startup (FR-008, FR-016b).

    Unreachable -> log an error and keep starting, uploads fail with a friendly
    message until Azure is back. Reachable but public -> refuse to start.
    """
    # pylint: disable=import-outside-toplevel
    from lumin8_storage import storage
    from lumin8_storage.exceptions import StorageUnavailable

    try:
        with storage.translate_errors("startup probe", config.container, config):
            properties = storage.build_container_client(
                config
            ).get_container_properties(timeout=5)
    except StorageUnavailable:
        logger.error(
            "Azure Blob Storage is unreachable at startup; uploads and downloads "
            "will fail until it is back (account=%s container=%s)",
            config.account_name,
            config.container,
        )
        return
    except Exception as err:  # pylint: disable=broad-exception-caught
        logger.error(
            "Azure Blob Storage startup probe failed (account=%s container=%s): %s",
            config.account_name,
            config.container,
            type(err).__name__,
        )
        return

    if properties.public_access is not None:
        raise ImproperlyConfigured(
            f"KIWI_AZURE_STORAGE_CONTAINER {config.container} allows public access; "
            "make it private"
        )


class Lumin8StorageConfig(AppConfig):
    name = "lumin8_storage"
    verbose_name = "Lumin8 Azure Blob Storage"

    def ready(self):
        config = getattr(settings, "LUMIN8_AZURE_STORAGE", None)
        if config is None or not config.active:
            return

        from lumin8_storage import signals  # pylint: disable=import-outside-toplevel

        signals.install_tolerant_receivers()

        if config.startup_probe:
            startup_probe(config)
