from io import StringIO

from azure.core.exceptions import (
    ClientAuthenticationError,
    HttpResponseError,
    ResourceNotFoundError,
    ServiceRequestError,
)
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from parameterized import parameterized

from lumin8_storage.tests.fakes import FakeAzureMixin


def forbidden():
    err = HttpResponseError(message="This request is not authorized")
    err.status_code = 403
    err.error_code = "AuthorizationPermissionMismatch"
    return err


class CheckAzureStorageTestCase(FakeAzureMixin, TestCase):
    def run_check(self):  # pylint: disable=no-self-use
        out = StringIO()
        call_command("check_azure_storage", stdout=out)
        return out.getvalue()

    def run_failing_check(self):
        out = StringIO()
        with self.assertRaises(CommandError) as context:
            call_command("check_azure_storage", stdout=out)
        self.assertEqual(context.exception.returncode, 2)
        output = out.getvalue()
        config = settings.LUMIN8_AZURE_STORAGE
        self.assertNotIn(config.account_key, output)
        self.assertNotIn(config.account_key, str(context.exception))
        return output

    def test_all_ok(self):
        output = self.run_check()

        for step in (
            "configuration",
            "credential",
            "container",
            "public access",
            "write",
            "read",
            "delete",
        ):
            self.assertIn(f"OK   {step}\n", output)
        self.assertNotIn("FAIL", output)
        self.assertNotIn(settings.LUMIN8_AZURE_STORAGE.account_key, output)
        # probe blob cleaned up
        self.assertEqual(self.container.blobs, {})
        self.assertIn("upload", dict(self.container.calls))
        self.assertTrue(
            dict(self.container.calls)["upload"].startswith(".lumin8-healthcheck/")
        )

    def test_auth_failure(self):
        self.container.fail_with(ClientAuthenticationError("Signature did not match"))
        output = self.run_failing_check()
        self.assertIn("FAIL credential: access denied", output)
        self.assertIn("KIWI_AZURE_STORAGE_ACCOUNT_KEY", output)

    def test_unreachable(self):
        self.container.fail_with(ServiceRequestError("Name or service not known"))
        output = self.run_failing_check()
        self.assertIn("FAIL credential: cannot reach the storage endpoint", output)
        self.assertIn("KIWI_AZURE_STORAGE_ENDPOINT", output)

    def test_missing_container(self):
        self.container.fail_with(
            ResourceNotFoundError("ContainerNotFound"), ops=["container"]
        )
        output = self.run_failing_check()
        self.assertIn("OK   credential", output)
        self.assertIn(
            "FAIL container: KIWI_AZURE_STORAGE_CONTAINER kiwi-test does not exist",
            output,
        )

    def test_public_container(self):
        self.container.set_public(True)
        output = self.run_failing_check()
        self.assertIn(
            "FAIL public access: KIWI_AZURE_STORAGE_CONTAINER kiwi-test", output
        )
        self.assertNotIn("OK   write", output)

    @parameterized.expand(
        [
            ("write", "upload"),
            ("read", "download"),
            ("delete", "delete"),
        ]
    )
    def test_permission_failure_names_operation(self, step, op):
        self.container.fail_with(forbidden(), ops=[op])
        output = self.run_failing_check()
        self.assertIn(f"FAIL {step}: cannot {step} blobs in kiwi-test", output)
        self.assertIn("AuthorizationPermissionMismatch", output)
