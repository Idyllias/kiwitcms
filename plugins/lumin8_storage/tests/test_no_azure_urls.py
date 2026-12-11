import json
from urllib.parse import urlsplit

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from lumin8_storage.tests.fakes import FakeAzureMixin
from tcms.tests import create_request_user, user_should_have_perm
from tcms.tests.factories import TestCaseFactory

FORBIDDEN = ("blob.core.windows.net", "sig=", "se=")


class NoAzureUrlsTestCase(FakeAzureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = create_request_user()
        for perm in (
            "attachments.add_attachment",
            "attachments.view_attachment",
            "testcases.view_testcase",
        ):
            user_should_have_perm(cls.user, perm)
        cls.case = TestCaseFactory()

    def setUp(self):
        super().setUp()
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.user.username, password="password"
        )
        self.client.post(
            reverse(
                "attachments:add",
                kwargs={
                    "app_label": "testcases",
                    "model_name": "testcase",
                    "pk": self.case.pk,
                },
            ),
            {"attachment_file": SimpleUploadedFile("evidence.png", b"\x89PNG")},
        )
        self.endpoint_host = urlsplit(settings.LUMIN8_AZURE_STORAGE.endpoint).netloc

    def assert_no_azure_reference(self, text):
        for needle in FORBIDDEN + (self.endpoint_host,):
            self.assertNotIn(needle, text)

    def test_test_case_page(self):
        response = self.client.get(reverse("testcases-get", args=[self.case.pk]))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("/uploads/attachments/testcases_testcase/", html)
        self.assert_no_azure_reference(html)

    def test_rpc_list_attachments(self):
        response = self.client.post(
            reverse("json-rpc"),
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": "TestCase.list_attachments",
                    "params": [self.case.pk],
                    "id": 1,
                }
            ),
            content_type="application/json",
        )
        text = response.content.decode()

        self.assertIn("/uploads/attachments/testcases_testcase/", text)
        self.assert_no_azure_reference(text)
