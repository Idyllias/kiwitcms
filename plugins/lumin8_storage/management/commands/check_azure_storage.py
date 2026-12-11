import os
import uuid

from azure.core.exceptions import (
    ClientAuthenticationError,
    HttpResponseError,
    ResourceNotFoundError,
    ServiceRequestError,
    ServiceResponseError,
)
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from lumin8_storage import storage

CREDENTIAL_HINT = (
    "check KIWI_AZURE_STORAGE_ACCOUNT_KEY / KIWI_AZURE_STORAGE_CONNECTION_STRING, "
    "or the managed identity and its 'Storage Blob Data Contributor' role"
)
NETWORK_ERRORS = (ServiceRequestError, ServiceResponseError)


def describe(err):
    """
    Short, secret-free description of an Azure error.
    """
    code = getattr(err, "error_code", None) or getattr(err, "status_code", None)
    return f"{type(err).__name__}" + (f" ({code})" if code else "")


class Command(BaseCommand):
    help = (
        "Check Azure Blob Storage settings and access: credential, container, "
        "private access, and write/read/delete permissions. Never prints secrets."
    )

    def ok(self, step):
        self.stdout.write(f"OK   {step}")

    def fail(self, step, reason):
        self.stdout.write(f"FAIL {step}: {reason}")
        raise CommandError(f"Azure storage check failed at step: {step}", returncode=2)

    def handle(self, *args, **options):
        config = getattr(settings, "LUMIN8_AZURE_STORAGE", None)
        if config is None:
            self.fail("configuration", "set the KIWI_AZURE_STORAGE_* variables first")
        self.ok("configuration")

        client = storage.build_container_client(config)
        properties = self.check_credential_and_container(client, config)

        if properties.public_access is not None:
            self.fail(
                "public access",
                f"KIWI_AZURE_STORAGE_CONTAINER {config.container} allows public "
                f"'{properties.public_access}' access; make it private",
            )
        self.ok("public access")

        self.check_read_write_delete(client, config)

    def check_credential_and_container(self, client, config):
        try:
            properties = client.get_container_properties(timeout=10)
        except ResourceNotFoundError:
            self.ok("credential")
            self.fail(
                "container",
                f"KIWI_AZURE_STORAGE_CONTAINER {config.container} does not exist "
                f"in account {config.account_name}",
            )
        except ClientAuthenticationError as err:
            self.fail(
                "credential", f"access denied, {describe(err)}: {CREDENTIAL_HINT}"
            )
        except NETWORK_ERRORS as err:
            self.fail(
                "credential",
                f"cannot reach the storage endpoint, {describe(err)}: check "
                "KIWI_AZURE_STORAGE_ENDPOINT / KIWI_AZURE_STORAGE_ACCOUNT_NAME and "
                "the network",
            )
        except HttpResponseError as err:
            self.fail(
                "credential", f"request refused, {describe(err)}: {CREDENTIAL_HINT}"
            )

        self.ok("credential")
        self.ok("container")
        return properties

    def check_read_write_delete(self, client, config):
        name = f"{config.prefix}.lumin8-healthcheck/{uuid.uuid4()}"
        payload = os.urandom(64)

        steps = (
            ("write", lambda: client.upload_blob(name, payload, overwrite=True)),
            ("read", lambda: client.download_blob(name).readall()),
            ("delete", lambda: client.delete_blob(name)),
        )
        for step, action in steps:
            try:
                result = action()
            except (HttpResponseError, *NETWORK_ERRORS) as err:
                self.fail(
                    step,
                    f"cannot {step} blobs in {config.container}, {describe(err)}: "
                    f"{CREDENTIAL_HINT}",
                )
            if step == "read" and result != payload:
                self.fail("read", "probe blob content did not match what was written")
            self.ok(step)
