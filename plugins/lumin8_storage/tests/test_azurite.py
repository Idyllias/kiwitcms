"""
End-to-end tests against the Azurite emulator. Skipped unless LUMIN8_AZURITE_URL
is set, for example:

    docker run --rm -p 10000:10000 mcr.microsoft.com/azure-storage/azurite \\
        azurite-blob --blobHost 0.0.0.0 --skipApiVersionCheck --loose
    LUMIN8_AZURITE_URL=http://127.0.0.1:10000/devstoreaccount1 \\
        ./manage.py test lumin8_storage.tests.test_azurite \\
        --settings=lumin8_storage.tests.settings
"""

import base64
import dataclasses
import hashlib
import json
import os
import shutil
import tempfile
import tracemalloc
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from io import StringIO

from attachments.models import Attachment
from azure.core.exceptions import ServiceRequestError
from azure.storage.blob import PublicAccess
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse

from lumin8_storage import storage
from lumin8_storage.tests.fakes import reset_default_storage
from tcms.tests import create_request_user, user_should_have_perm
from tcms.tests.factories import TestCaseFactory, UserFactory

AZURITE = os.environ.get("LUMIN8_AZURITE_URL")
MIB = 1024 * 1024


def unique_container():
    return f"kiwi-it-{uuid.uuid4().hex[:12]}"


@unittest.skipUnless(AZURITE, "LUMIN8_AZURITE_URL not set")
class AzuriteTestCase(TransactionTestCase):
    """
    Each class gets its own private container; ``self.config`` points at it.
    """

    # TransactionTestCase empties every table after each test, including rows
    # that Kiwi's data migrations created (e.g. TestCaseStatus); restore them.
    serialized_rollback = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = dataclasses.replace(
            settings.LUMIN8_AZURE_STORAGE, container=unique_container()
        )
        cls.container = storage.build_container_client(cls.config)
        try:
            cls.container.create_container()
        except ServiceRequestError:
            raise RuntimeError(
                f"Azurite is not reachable at {AZURITE}; start it first "
                "(see the docstring of lumin8_storage.tests.test_azurite)"
            ) from None
        cls.settings_override = override_settings(LUMIN8_AZURE_STORAGE=cls.config)
        cls.settings_override.enable()
        reset_default_storage()

    @classmethod
    def tearDownClass(cls):
        cls.settings_override.disable()
        reset_default_storage()
        cls.container.delete_container()
        super().tearDownClass()

    def make_user(self):  # pylint: disable=no-self-use
        user = create_request_user()
        for perm in (
            "attachments.add_attachment",
            "attachments.view_attachment",
            "attachments.delete_attachment",
        ):
            user_should_have_perm(user, perm)
        client = Client()
        client.login(  # nosec:B106:hardcoded_password_funcarg
            username=user.username, password="password"
        )
        return user, client

    def blob_bytes(self, name):
        return self.container.download_blob(self.config.prefix + name).readall()


class UploadDownloadDeleteTestCase(AzuriteTestCase):
    def test_ui_and_rpc_upload_download_delete(self):
        _user, client = self.make_user()
        case = TestCaseFactory()

        client.post(
            reverse(
                "attachments:add",
                kwargs={
                    "app_label": "testcases",
                    "model_name": "testcase",
                    "pk": case.pk,
                },
            ),
            {"attachment_file": SimpleUploadedFile("ui.txt", b"from the UI")},
        )
        client.post(
            reverse("json-rpc"),
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": "TestCase.add_attachment",
                    "params": [
                        case.pk,
                        "rpc.txt",
                        base64.b64encode(b"from RPC").decode(),
                    ],
                    "id": 1,
                }
            ),
            content_type="application/json",
        )

        expected = {"ui.txt": b"from the UI", "rpc.txt": b"from RPC"}
        attachments = list(Attachment.objects.all())
        self.assertEqual(len(attachments), 2)
        for attachment in attachments:
            data = expected[attachment.filename]
            self.assertEqual(self.blob_bytes(attachment.attachment_file.name), data)
            response = client.get(attachment.attachment_file.url)
            self.assertEqual(b"".join(response.streaming_content), data)

        victim = attachments[0]
        client.get(reverse("attachments:delete", args=[victim.pk]))
        self.assertFalse(Attachment.objects.filter(pk=victim.pk).exists())
        self.assertFalse(
            self.container.get_blob_client(
                self.config.prefix + victim.attachment_file.name
            ).exists()
        )


class MigrationTestCase(AzuriteTestCase):
    def test_migrate_twice_is_clean(self):
        source = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, source)
        user = UserFactory()
        for index in range(3):
            name = f"attachments/auth_user/{user.pk}/file{index}.txt"
            os.makedirs(os.path.dirname(os.path.join(source, name)), exist_ok=True)
            with open(os.path.join(source, name), "wb") as handle:
                handle.write(f"content {index}".encode())
            Attachment.objects.create(
                content_object=user, creator=user, attachment_file=name
            )

        first, second = StringIO(), StringIO()
        call_command("migrate_uploads_to_azure", source=source, stdout=first)
        call_command("migrate_uploads_to_azure", source=source, stdout=second)

        self.assertIn("copied=3 skipped=0 failed=0", first.getvalue())
        self.assertIn("copied=0 skipped=3 failed=0", second.getvalue())


class CheckCommandTestCase(AzuriteTestCase):
    def test_private_container_ok(self):
        out = StringIO()
        call_command("check_azure_storage", stdout=out)
        self.assertNotIn("FAIL", out.getvalue())

    def test_public_container_reported(self):
        public = dataclasses.replace(self.config, container=unique_container())
        client = storage.build_container_client(public)
        client.create_container(public_access=PublicAccess.BLOB)
        self.addCleanup(client.delete_container)

        out = StringIO()
        with override_settings(LUMIN8_AZURE_STORAGE=public):
            with self.assertRaises(CommandError) as context:
                call_command("check_azure_storage", stdout=out)

        self.assertEqual(context.exception.returncode, 2)
        self.assertIn("FAIL public access", out.getvalue())


class LargeDownloadTestCase(AzuriteTestCase):
    size = 100 * MIB

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.name = "attachments/large/big.bin"
        digest = hashlib.sha256()
        # upload from a temporary file so the test itself stays memory-light
        with tempfile.NamedTemporaryFile() as handle:
            for _ in range(cls.size // MIB):
                chunk = os.urandom(MIB)
                digest.update(chunk)  # pylint: disable=objects-update-used
                handle.write(chunk)
            handle.flush()
            storage.AzureBlobStorage(cls.config).upload_from_path(cls.name, handle.name)
        cls.sha256 = digest.hexdigest()

    def download_sha256(self, client):
        response = client.get(f"/uploads/{self.name}")
        self.assertEqual(response.status_code, 200)
        digest = hashlib.sha256()
        for chunk in response.streaming_content:
            digest.update(chunk)  # pylint: disable=objects-update-used
        return digest.hexdigest()

    def test_100mb_download_streams_with_bounded_memory(self):
        _user, client = self.make_user()

        tracemalloc.start()
        try:
            baseline = tracemalloc.get_traced_memory()[0]
            sha256 = self.download_sha256(client)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

        self.assertEqual(sha256, self.sha256)
        self.assertLess(peak - baseline, 10 * MIB)

    def test_ten_concurrent_downloads(self):
        _user, client = self.make_user()
        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(lambda _: self.download_sha256(client), range(10)))
        self.assertEqual(results, [self.sha256] * 10)
