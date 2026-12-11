import dataclasses
import hashlib
from datetime import datetime
from unittest import mock

from azure.core.exceptions import ResourceExistsError
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase, override_settings

from lumin8_storage.storage import SAVE_ATTEMPTS, AzureBlobStorage
from lumin8_storage.tests.fakes import FakeAzureMixin


class AzureBlobStorageTestCase(FakeAzureMixin, TestCase):
    def test_default_storage_is_azure(self):
        default_storage.exists("x")
        wrapped = default_storage._wrapped  # pylint: disable=protected-access
        self.assertIsInstance(wrapped, AzureBlobStorage)

    def test_save_stores_octet_stream_with_md5(self):
        data = b"<script>alert(1)</script> not executed"
        name = default_storage.save(
            "attachments/testcases_testcase/1/a.html", ContentFile(data)
        )

        self.assertEqual(name, "attachments/testcases_testcase/1/a.html")
        stored = self.container.blobs[name]
        self.assertEqual(stored["data"], data)
        content_settings = stored["properties"].content_settings
        self.assertEqual(content_settings.content_type, "application/octet-stream")
        self.assertEqual(content_settings.content_md5, hashlib.md5(data).digest())
        self.assertEqual(self.container.upload_kwargs[-1]["length"], len(data))

    def test_save_honours_prefix(self):
        prefixed = AzureBlobStorage(
            config=dataclasses.replace(settings.LUMIN8_AZURE_STORAGE, prefix="kiwi/")
        )
        name = prefixed.save("attachments/a.txt", ContentFile(b"abc"))

        self.assertEqual(name, "attachments/a.txt")
        self.assertIn("kiwi/attachments/a.txt", self.container.blobs)
        self.assertTrue(prefixed.exists("attachments/a.txt"))
        self.assertEqual(prefixed.url(name), "/uploads/attachments/a.txt")

    def test_same_name_twice_gets_unique_name(self):
        first = default_storage.save("attachments/report.txt", ContentFile(b"one"))
        second = default_storage.save("attachments/report.txt", ContentFile(b"two"))

        self.assertEqual(first, "attachments/report.txt")
        self.assertNotEqual(first, second)
        self.assertTrue(second.startswith("attachments/report_"))
        self.assertTrue(second.endswith(".txt"))
        self.assertEqual(self.container.blobs[first]["data"], b"one")
        self.assertEqual(self.container.blobs[second]["data"], b"two")

    def test_concurrent_upload_taking_the_name_gets_retried(self):
        # another request uploaded the blob after our exists() check said free
        self.container.put("attachments/race.txt", b"theirs")
        # race.txt: stale "free", then (retry) taken; race_<random>.txt: free
        answers = [False, True, False]

        with mock.patch.object(AzureBlobStorage, "exists", side_effect=answers):
            with self.assertLogs("lumin8_storage", "INFO"):
                name = default_storage.save(
                    "attachments/race.txt", ContentFile(b"ours")
                )

        self.assertNotEqual(name, "attachments/race.txt")
        self.assertTrue(name.startswith("attachments/race_"))
        self.assertEqual(
            self.container.blobs["attachments/race.txt"]["data"], b"theirs"
        )
        self.assertEqual(self.container.blobs[name]["data"], b"ours")

    def test_name_taken_on_every_attempt_raises(self):
        with mock.patch.object(AzureBlobStorage, "exists", return_value=False):
            self.container.put("attachments/busy.txt", b"theirs")
            with self.assertRaises(ResourceExistsError):
                default_storage.save("attachments/busy.txt", ContentFile(b"ours"))

        uploads = sum(op == "upload" for op, _name in self.container.calls)
        self.assertEqual(uploads, SAVE_ATTEMPTS)

    def test_url_is_relative_media_url(self):
        url = default_storage.url("attachments/a b/ü.png")

        self.assertEqual(url, "/uploads/attachments/a%20b/%C3%BC.png")
        self.assertNotIn("blob.core.windows.net", url)
        self.assertNotIn("127.0.0.1", url)

    def test_exists_size_and_modified_time(self):
        self.container.put("attachments/a.txt", b"12345")

        self.assertTrue(default_storage.exists("attachments/a.txt"))
        self.assertFalse(default_storage.exists("attachments/missing.txt"))
        self.assertEqual(default_storage.size("attachments/a.txt"), 5)
        modified = default_storage.get_modified_time("attachments/a.txt")
        self.assertIsInstance(modified, datetime)
        self.assertEqual(modified.tzinfo is not None, settings.USE_TZ)

    def test_modified_time_follows_use_tz(self):
        self.container.put("attachments/a.txt", b"12345")
        for use_tz in (True, False):
            with override_settings(USE_TZ=use_tz):
                modified = default_storage.get_modified_time("attachments/a.txt")
                self.assertEqual(modified.tzinfo is not None, use_tz)

    def test_delete_removes_blob_and_ignores_missing(self):
        self.container.put("attachments/a.txt", b"12345")

        default_storage.delete("attachments/a.txt")
        self.assertNotIn("attachments/a.txt", self.container.blobs)
        default_storage.delete("attachments/a.txt")  # already gone: no error

    def test_open_returns_content(self):
        self.container.put("attachments/a.txt", b"hello")

        with default_storage.open("attachments/a.txt") as handle:
            self.assertEqual(handle.read(), b"hello")

    def test_open_missing_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            default_storage.open("attachments/missing.txt")

    def test_open_stream_yields_chunks(self):
        data = b"a" * (2 * 1024 * 1024 + 10)
        self.container.put("attachments/big.bin", data)

        properties, chunks = default_storage.open_stream("attachments/big.bin")
        parts = list(chunks)

        self.assertEqual(properties.size, len(data))
        self.assertEqual(len(parts), 3)
        self.assertEqual(b"".join(parts), data)

    def test_open_stream_missing_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            default_storage.open_stream("attachments/missing.bin")
