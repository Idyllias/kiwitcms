from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase
from django.urls import resolve, reverse

from lumin8_storage import urls, views


class OverlayUrlconfTestCase(SimpleTestCase):
    def test_uploads_served_by_overlay(self):
        match = resolve("/uploads/attachments/x.txt")
        self.assertIs(match.func.view_class, views.ServeUpload)
        self.assertEqual(match.kwargs, {"path": "attachments/x.txt"})

    def test_attachment_delete_wrapped(self):
        url = reverse("attachments:delete", args=[1])
        self.assertEqual(url, "/attachments/delete/1/")
        self.assertIs(resolve(url).func.view_class, views.DeleteAttachmentStrict)

    def test_upstream_routes_still_resolve(self):
        self.assertEqual(reverse("core-views-index"), "/")
        self.assertEqual(reverse("json-rpc"), "/json-rpc/")
        self.assertEqual(
            reverse(
                "attachments:add",
                kwargs={"app_label": "testcases", "model_name": "testcase", "pk": 1},
            ),
            "/attachments/add-for/testcases/testcase/1/",
        )

    def test_handler500_reexported(self):
        self.assertEqual(urls.handler500, "tcms.core.views.server_error")

    def test_system_check_passes(self):  # pylint: disable=no-self-use
        call_command("check", stdout=StringIO(), stderr=StringIO())
