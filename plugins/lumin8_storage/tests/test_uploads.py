import json
from urllib.parse import urlsplit

from attachments.models import Attachment
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from lumin8_storage.tests.fakes import FakeAzureMixin, b64
from tcms.tests import create_request_user, user_should_have_perm
from tcms.tests.factories import TestCaseFactory


def json_rpc(client, method, params):
    response = client.post(
        reverse("json-rpc"),
        data=json.dumps(
            {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
        ),
        content_type="application/json",
    )
    return json.loads(response.content)


def streamed(response):
    return b"".join(response.streaming_content)


class UploadTestCase(FakeAzureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = create_request_user()
        for perm in (
            "attachments.add_attachment",
            "attachments.view_attachment",
            "attachments.delete_attachment",
        ):
            user_should_have_perm(cls.user, perm)
        cls.case = TestCaseFactory()

    def setUp(self):
        super().setUp()
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.user.username, password="password"
        )
        self.add_url = reverse(
            "attachments:add",
            kwargs={
                "app_label": "testcases",
                "model_name": "testcase",
                "pk": self.case.pk,
            },
        )

    def assert_downloads(self, url, data):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(streamed(response), data)

    def test_ui_upload_download_and_delete(self):
        data = b"Hello Azure"
        response = self.client.post(
            self.add_url,
            {
                "attachment_file": SimpleUploadedFile("notes.txt", data),
                "next": "/case/1/",
            },
        )
        self.assertEqual(response.status_code, 302)

        attachment = Attachment.objects.get()
        name = attachment.attachment_file.name
        self.assertEqual(
            name, f"attachments/testcases_testcase/{self.case.pk}/notes.txt"
        )
        self.assertEqual(self.container.blobs[name]["data"], data)
        self.assertEqual(attachment.attachment_file.url, f"/uploads/{name}")
        self.assert_downloads(attachment.attachment_file.url, data)

        response = self.client.get(
            reverse("attachments:delete", args=[attachment.pk]) + "?next=/case/1/"
        )
        self.assertRedirects(response, "/case/1/", fetch_redirect_response=False)
        self.assertFalse(Attachment.objects.exists())
        self.assertNotIn(name, self.container.blobs)

    def test_rpc_testcase_add_attachment(self):
        data = b"rpc file"
        result = json_rpc(
            self.client, "TestCase.add_attachment", [self.case.pk, "rpc.log", b64(data)]
        )
        self.assertNotIn("error", result)

        attachment = Attachment.objects.get()
        self.assertEqual(
            self.container.blobs[attachment.attachment_file.name]["data"], data
        )

        listed = json_rpc(self.client, "TestCase.list_attachments", [self.case.pk])
        url = listed["result"][0]["url"]
        self.assertIn("/uploads/attachments/testcases_testcase/", url)
        self.assert_downloads(urlsplit(url).path, data)

    def test_rpc_user_add_attachment_for_markdown_editor(self):
        data = b"\x89PNG\r\n\x1a\n fake image"
        result = json_rpc(self.client, "User.add_attachment", ["screen.png", b64(data)])

        url = result["result"]["url"]
        self.assertTrue(url.startswith("/uploads/attachments/"), url)
        self.assertEqual(result["result"]["filename"], "screen.png")
        response = self.client.get(url)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(streamed(response), data)

    @override_settings(FILE_UPLOAD_MAX_SIZE=1024)
    def test_size_limit(self):
        too_big = self.client.post(
            self.add_url,
            {"attachment_file": SimpleUploadedFile("big.txt", b"x" * 1025)},
            HTTP_X_RETURN_FORM_ERRORS="1",
        )
        self.assertEqual(too_big.status_code, 400)
        self.assertIn("attachment_file", json.loads(too_big.content))
        self.assertFalse(Attachment.objects.exists())
        self.assertEqual(self.container.blobs, {})

        exact = self.client.post(
            self.add_url,
            {"attachment_file": SimpleUploadedFile("ok.txt", b"x" * 1024)},
        )
        self.assertEqual(exact.status_code, 302)
        self.assertEqual(Attachment.objects.count(), 1)
        self.assertEqual(len(self.container.blobs), 1)
