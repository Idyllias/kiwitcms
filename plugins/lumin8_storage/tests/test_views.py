from azure.core.exceptions import ServiceRequestError
from django.test import TestCase
from parameterized import parameterized

from lumin8_storage.exceptions import UNAVAILABLE_MESSAGE
from lumin8_storage.tests.fakes import FakeAzureMixin
from tcms.tests import create_request_user, user_should_have_perm

PNG = b"\x89PNG\r\n\x1a\n...."


class ServeUploadTestCase(FakeAzureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = create_request_user()
        user_should_have_perm(cls.viewer, "attachments.view_attachment")

        cls.stranger = create_request_user()

    def login(self, user):
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=user.username, password="password"
        )

    def setUp(self):
        super().setUp()
        self.container.put("attachments/a.txt", b"hello world")

    def test_anonymous_forbidden(self):
        response = self.client.get("/uploads/attachments/a.txt")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.container.calls, [])

    def test_user_without_permission_forbidden(self):
        self.login(self.stranger)
        response = self.client.get("/uploads/attachments/a.txt")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.container.calls, [])

    def test_permitted_user_gets_stream_and_headers(self):
        self.login(self.viewer)
        response = self.client.get("/uploads/attachments/a.txt")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.streaming)
        self.assertEqual(b"".join(response.streaming_content), b"hello world")
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(response["Content-Length"], "11")
        self.assertEqual(
            response["Content-Disposition"], "inline; filename*=UTF-8''a.txt"
        )
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(
            response["Content-Security-Policy"], "default-src 'none'; sandbox"
        )
        self.assertEqual(response["Cache-Control"], "private, no-cache")
        self.assertTrue(response["ETag"].startswith('"0x'))
        self.assertIn("GMT", response["Last-Modified"])
        self.assertFalse(response.has_header("Location"))

    @parameterized.expand(
        [
            ("p.png", "image/png"),
            ("p.PNG", "image/png"),
            ("p.jpg", "image/jpeg"),
            ("p.JPEG", "image/jpeg"),
            ("p.gif", "image/gif"),
            ("p.webp", "image/webp"),
            ("p.svg", "text/plain; charset=utf-8"),
            ("p.html", "text/plain; charset=utf-8"),
            ("p.js", "text/plain; charset=utf-8"),
            ("noextension", "text/plain; charset=utf-8"),
        ]
    )
    def test_content_types(self, filename, expected):
        self.container.put(f"attachments/{filename}", PNG)
        self.login(self.viewer)

        response = self.client.get(f"/uploads/attachments/{filename}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], expected)
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

    def test_non_ascii_filename_encoded(self):
        self.container.put("attachments/отчёт 1.txt", b"x")
        self.login(self.viewer)

        response = self.client.get(
            "/uploads/attachments/%D0%BE%D1%82%D1%87%D1%91%D1%82%201.txt"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Disposition"],
            "inline; filename*=UTF-8''%D0%BE%D1%82%D1%87%D1%91%D1%82%201.txt",
        )

    def test_if_none_match_returns_304(self):
        self.login(self.viewer)
        etag = self.client.get("/uploads/attachments/a.txt")["ETag"]

        response = self.client.get(
            "/uploads/attachments/a.txt", HTTP_IF_NONE_MATCH=etag
        )

        self.assertEqual(response.status_code, 304)
        self.assertEqual(response["ETag"], etag)

    def test_stale_if_none_match_returns_200(self):
        self.login(self.viewer)
        response = self.client.get(
            "/uploads/attachments/a.txt", HTTP_IF_NONE_MATCH='"old"'
        )
        self.assertEqual(response.status_code, 200)

    def test_missing_blob_404(self):
        self.login(self.viewer)
        response = self.client.get("/uploads/attachments/missing.txt")
        self.assertEqual(response.status_code, 404)

    @parameterized.expand(
        [
            ("dotdot", "/uploads/../x"),
            ("encoded-dotdot", "/uploads/%2e%2e/x"),
            ("absolute", "/uploads//etc/passwd"),
            ("inner-dotdot", "/uploads/a/../../b"),
            ("dot-segment", "/uploads/a/./b"),
            ("nul", "/uploads/a%00b"),
            ("backslash", "/uploads/a%5C..%5C..%5Cb"),
        ]
    )
    def test_path_traversal_rejected(self, _name, url):
        self.login(self.viewer)
        self.container.calls.clear()

        response = self.client.get(url)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.container.calls, [])

    def test_storage_unavailable_503(self):
        self.login(self.viewer)
        self.container.fail_with(ServiceRequestError("down"))

        with self.assertLogs("lumin8_storage", "ERROR"):
            response = self.client.get("/uploads/attachments/a.txt")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Retry-After"], "30")
        self.assertEqual(response.content.decode(), UNAVAILABLE_MESSAGE)
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")
