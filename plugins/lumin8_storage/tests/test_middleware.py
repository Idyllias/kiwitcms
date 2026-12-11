import json

from attachments.models import Attachment
from azure.core.exceptions import ServiceRequestError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse

from lumin8_storage.exceptions import UNAVAILABLE_MESSAGE, StorageUnavailable
from lumin8_storage.middleware import StorageUnavailableMiddleware
from lumin8_storage.tests.fakes import FakeAzureMixin, shown_messages
from tcms.tests import create_request_user, user_should_have_perm
from tcms.tests.factories import TestCaseFactory


class UploadDuringOutageTestCase(FakeAzureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = create_request_user()
        user_should_have_perm(cls.user, "attachments.add_attachment")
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
        self.container.fail_with(ServiceRequestError("connection refused"))

    def post_upload(self, **extra):
        # Model.save() marks the surrounding atomic block for rollback when the
        # file upload fails; in production requests run in autocommit mode, in
        # tests a savepoint keeps the TestCase transaction usable
        with self.assertLogs("lumin8_storage", "ERROR"), transaction.atomic():
            return self.client.post(
                self.add_url,
                {
                    "attachment_file": SimpleUploadedFile("a.txt", b"data"),
                    "next": "/case/1/",
                },
                **extra,
            )

    def test_widget_upload_gets_json_error(self):
        response = self.post_upload(HTTP_X_RETURN_FORM_ERRORS="1")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            json.loads(response.content), {"attachment_file": [UNAVAILABLE_MESSAGE]}
        )
        self.assertEqual(Attachment.objects.count(), 0)

    def test_form_upload_redirects_with_message(self):
        response = self.post_upload()

        self.assertRedirects(response, "/case/1/", fetch_redirect_response=False)
        self.assertEqual(shown_messages(self.client), [UNAVAILABLE_MESSAGE])
        self.assertEqual(Attachment.objects.count(), 0)

    def test_rpc_upload_returns_rpc_error(self):
        with self.assertLogs("lumin8_storage", "ERROR"), transaction.atomic():
            response = self.client.post(
                reverse("json-rpc"),
                data=json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "TestCase.add_attachment",
                        "params": [self.case.pk, "a.txt", "ZGF0YQ=="],
                        "id": 1,
                    }
                ),
                content_type="application/json",
            )

        error = json.loads(response.content)["error"]
        self.assertEqual(error["message"], UNAVAILABLE_MESSAGE)
        self.assertEqual(Attachment.objects.count(), 0)

    def test_external_redirect_target_ignored(self):
        with self.assertLogs("lumin8_storage", "ERROR"), transaction.atomic():
            response = self.client.post(
                self.add_url,
                {
                    "attachment_file": SimpleUploadedFile("a.txt", b"data"),
                    "next": "https://evil.example.com/",
                },
            )
        self.assertRedirects(response, "/", fetch_redirect_response=False)


class MiddlewareUnitTestCase(TestCase):
    def setUp(self):
        self.middleware = StorageUnavailableMiddleware(lambda request: HttpResponse())

    def test_other_exceptions_ignored(self):
        request = RequestFactory().get("/")
        self.assertIsNone(self.middleware.process_exception(request, ValueError()))

    def test_other_pages_get_503(self):
        request = RequestFactory().get("/plan/1/")
        response = self.middleware.process_exception(request, StorageUnavailable())

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Retry-After"], "30")
        self.assertEqual(response.content.decode(), UNAVAILABLE_MESSAGE)
