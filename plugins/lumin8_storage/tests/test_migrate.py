import os
import shutil
import tempfile
from io import StringIO

from attachments.models import Attachment
from azure.core.exceptions import HttpResponseError, ServiceRequestError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from lumin8_storage.tests.fakes import FakeAzureMixin
from tcms.tests.factories import UserFactory


class MigrateUploadsTestCase(FakeAzureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.source = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.source)
        self.user = UserFactory()
        self.names = []
        for index in range(3):
            name = f"attachments/auth_user/{self.user.pk}/file{index}.txt"
            self.write_source(name, f"content {index}".encode())
            Attachment.objects.create(
                content_object=self.user, creator=self.user, attachment_file=name
            )
            self.names.append(name)

    def write_source(self, name, data):
        path = os.path.join(self.source, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def migrate(self, *args, **kwargs):
        out = StringIO()
        call_command(
            "migrate_uploads_to_azure", *args, source=self.source, stdout=out, **kwargs
        )
        return out.getvalue()

    def migrate_failing(self, **kwargs):
        out = StringIO()
        with self.assertRaises(CommandError) as context:
            call_command(
                "migrate_uploads_to_azure", source=self.source, stdout=out, **kwargs
            )
        self.assertEqual(context.exception.returncode, 1)
        return out.getvalue()

    def test_first_run_copies_second_run_skips(self):
        first = self.migrate()
        self.assertIn("copied=3 skipped=0 failed=0", first)
        for index, name in enumerate(self.names):
            self.assertEqual(
                self.container.blobs[name]["data"], f"content {index}".encode()
            )
            self.assertIsNotNone(
                self.container.blobs[name]["properties"].content_settings.content_md5
            )

        second = self.migrate()
        self.assertIn("copied=0 skipped=3 failed=0", second)

    def test_azure_only_file_is_skipped(self):
        self.migrate()
        os.unlink(os.path.join(self.source, self.names[0]))

        output = self.migrate()
        self.assertIn("copied=0 skipped=3 failed=0", output)

    def test_corrupted_blob_is_reuploaded(self):
        self.migrate()
        self.container.put(self.names[1], b"partial")  # wrong size, no MD5

        output = self.migrate()
        self.assertIn("copied=1 skipped=2 failed=0", output)
        self.assertEqual(self.container.blobs[self.names[1]]["data"], b"content 1")

    def test_same_size_different_content_is_reuploaded(self):
        self.migrate()
        self.container.put_with_md5(self.names[2], b"CONTENT 2")

        output = self.migrate()
        self.assertIn("copied=1 skipped=2 failed=0", output)
        self.assertEqual(self.container.blobs[self.names[2]]["data"], b"content 2")

    def test_missing_source_and_blob_fails(self):
        os.unlink(os.path.join(self.source, self.names[0]))
        attachment = Attachment.objects.get(attachment_file=self.names[0])

        output = self.migrate_failing()
        self.assertIn("copied=2 skipped=0 failed=1", output)
        self.assertIn(f"FAILED {attachment.pk} {self.names[0]} missing-source", output)

    def test_storage_outage_reported_per_file(self):
        self.container.fail_with(ServiceRequestError("down"))

        with self.assertLogs("lumin8_storage", "ERROR"):
            output = self.migrate_failing()

        self.assertIn("copied=0 skipped=0 failed=3", output)
        self.assertEqual(output.count("upload-error"), 3)

    def test_client_error_reported_per_file(self):
        # a 4xx that is not an outage must not abort the run before the summary
        error = HttpResponseError(message="The value for one of the headers is bad")
        error.status_code = 400
        self.container.fail_with(error, ops=["upload"])

        output = self.migrate_failing()

        self.assertIn("copied=0 skipped=0 failed=3", output)
        self.assertEqual(output.count("upload-error (HttpResponseError status=400)"), 3)
        self.assertNotIn("headers is bad", output)

    def test_dry_run_writes_nothing(self):
        output = self.migrate(dry_run=True)

        self.assertIn("dry-run: copied=3 skipped=0 failed=0", output)
        self.assertEqual(self.container.blobs, {})

    def test_source_files_untouched(self):
        before = {}
        for name in self.names:
            path = os.path.join(self.source, name)
            with open(path, "rb") as handle:
                before[name] = (os.stat(path).st_mtime_ns, handle.read())

        self.migrate()

        for name in self.names:
            path = os.path.join(self.source, name)
            with open(path, "rb") as handle:
                self.assertEqual(
                    before[name], (os.stat(path).st_mtime_ns, handle.read())
                )

    def test_progress_every_100_rows(self):
        for index in range(97):
            name = f"attachments/auth_user/{self.user.pk}/bulk{index}.txt"
            self.write_source(name, b"x")
            Attachment.objects.create(
                content_object=self.user, creator=self.user, attachment_file=name
            )

        output = self.migrate()
        self.assertIn("processed 100 attachments", output)
        self.assertIn("copied=100 skipped=0 failed=0", output)

    def test_default_source_is_media_root(self):
        with override_settings(MEDIA_ROOT=self.source):
            out = StringIO()
            call_command("migrate_uploads_to_azure", stdout=out)
        self.assertIn("copied=3", out.getvalue())

    def test_requires_azure_configuration(self):
        with override_settings(LUMIN8_AZURE_STORAGE=None):
            with self.assertRaises(CommandError) as context:
                call_command("migrate_uploads_to_azure", stdout=StringIO())
        self.assertIn("KIWI_AZURE_STORAGE_", str(context.exception))
