import json

from attachments.models import Attachment
from azure.core.exceptions import HttpResponseError, ServiceRequestError
from django.test import TestCase
from django.urls import reverse
from parameterized import parameterized

from lumin8_storage.exceptions import UNAVAILABLE_MESSAGE
from lumin8_storage.signals import attachment_senders, install_tolerant_receivers
from lumin8_storage.tests.fakes import FakeAzureMixin, shown_messages
from tcms.bugs.tests.factory import BugFactory
from tcms.tests import create_request_user, user_should_have_perm
from tcms.tests.factories import (
    TestCaseFactory,
    TestExecutionFactory,
    TestPlanFactory,
    TestRunFactory,
)

DOWN = ServiceRequestError("connection refused")


def forbidden():
    """What Azure returns when the identity lacks the Blob Data role."""
    err = HttpResponseError(message="This request is not authorized")
    err.status_code = 403
    err.error_code = "AuthorizationPermissionMismatch"
    return err


class DeleteTestMixin(FakeAzureMixin):
    # pylint: disable=invalid-name
    @classmethod
    def setUpTestData(cls):
        cls.user = create_request_user()
        for perm in ("attachments.delete_attachment", "attachments.view_attachment"):
            user_should_have_perm(cls.user, perm)

    def setUp(self):
        super().setUp()
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=self.user.username, password="password"
        )

    def attach(self, obj, filename="a.txt"):
        meta = obj._meta  # pylint: disable=protected-access
        name = f"attachments/{meta.app_label}_{meta.model_name}/{obj.pk}/{filename}"
        self.container.put(name, b"data")
        return Attachment.objects.create(
            content_object=obj, creator=self.user, attachment_file=name
        )

    def messages(self, _response):
        return shown_messages(self.client)


class StrictDeleteTestCase(DeleteTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.attachment = self.attach(TestCaseFactory())
        self.name = self.attachment.attachment_file.name
        self.url = (
            reverse("attachments:delete", args=[self.attachment.pk]) + "?next=/case/"
        )

    def assert_refused(self, response):
        self.assertRedirects(response, "/case/", fetch_redirect_response=False)
        self.assertEqual(self.messages(response), [UNAVAILABLE_MESSAGE])
        self.assertTrue(Attachment.objects.filter(pk=self.attachment.pk).exists())
        self.assertIn(self.name, self.container.blobs)

    def test_outage_on_exists_keeps_everything(self):
        self.container.fail_with(DOWN, ops=["exists"])

        with self.assertNoLogs("lumin8_storage.leftover"):
            with self.assertLogs("lumin8_storage", "ERROR"):
                response = self.client.get(self.url)

        self.assert_refused(response)

    def test_outage_on_delete_rolls_back(self):
        self.container.fail_with(DOWN, ops=["delete"])

        with self.assertNoLogs("lumin8_storage.leftover"):
            with self.assertLogs("lumin8_storage", "ERROR"):
                response = self.client.get(self.url)

        self.assert_refused(response)

    def test_forbidden_on_delete_rolls_back(self):
        self.container.fail_with(forbidden(), ops=["delete"])

        with self.assertLogs("lumin8_storage", "ERROR"):
            response = self.client.get(self.url)

        self.assert_refused(response)

    def test_failure_keeps_earlier_messages(self):
        # a successful delete leaves its message pending for the next page
        other = self.attach(TestCaseFactory(), "other.txt")
        self.client.get(reverse("attachments:delete", args=[other.pk]))
        self.container.fail_with(DOWN, ops=["delete"])

        with self.assertLogs("lumin8_storage", "ERROR"):
            response = self.client.get(self.url)

        self.assertRedirects(response, "/case/", fetch_redirect_response=False)
        self.assertEqual(
            self.messages(response),
            ["Your attachment was deleted.", UNAVAILABLE_MESSAGE],
        )
        self.assertTrue(Attachment.objects.filter(pk=self.attachment.pk).exists())

    def test_success(self):
        response = self.client.get(self.url)

        self.assertRedirects(response, "/case/", fetch_redirect_response=False)
        self.assertEqual(self.messages(response), ["Your attachment was deleted."])
        self.assertFalse(Attachment.objects.filter(pk=self.attachment.pk).exists())
        self.assertNotIn(self.name, self.container.blobs)

    def test_blob_already_missing(self):
        del self.container.blobs[self.name]

        response = self.client.get(self.url)

        self.assertEqual(self.messages(response), ["Your attachment was deleted."])
        self.assertFalse(Attachment.objects.filter(pk=self.attachment.pk).exists())

    def test_permissions_still_enforced_upstream(self):
        other = create_request_user()
        user_should_have_perm(other, "attachments.delete_attachment")
        self.client.login(  # nosec:B106:hardcoded_password_funcarg
            username=other.username, password="password"
        )

        self.client.get(self.url)

        self.assertTrue(Attachment.objects.filter(pk=self.attachment.pk).exists())
        self.assertIn(self.name, self.container.blobs)

    def test_anonymous_redirected_to_login(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])
        self.assertTrue(Attachment.objects.filter(pk=self.attachment.pk).exists())


class RpcRemoveAttachmentTestCase(DeleteTestMixin, TestCase):
    def remove(self, attachment):
        response = self.client.post(
            reverse("json-rpc"),
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": "Attachment.remove_attachment",
                    "params": [attachment.pk],
                    "id": 1,
                }
            ),
            content_type="application/json",
        )
        return json.loads(response.content)

    def test_delete_failure_logs_one_leftover(self):
        attachment = self.attach(TestCaseFactory())
        self.container.fail_with(DOWN, ops=["delete"])

        with self.assertLogs("lumin8_storage.leftover", "ERROR") as logs:
            self.remove(attachment)

        # accepted exception in FR-012a: upstream swallows delete errors
        self.assertFalse(Attachment.objects.filter(pk=attachment.pk).exists())
        self.assertEqual(len(logs.output), 1)
        self.assertIn(
            f"leftover blob: {attachment.attachment_file.name}", logs.output[0]
        )

    def test_forbidden_delete_logs_one_leftover(self):
        attachment = self.attach(TestCaseFactory())
        self.container.fail_with(forbidden(), ops=["delete"])

        with self.assertLogs("lumin8_storage.leftover", "ERROR") as logs:
            self.remove(attachment)

        self.assertEqual(len(logs.output), 1)
        self.assertIn(
            f"leftover blob: {attachment.attachment_file.name}", logs.output[0]
        )

    def test_outage_on_exists_keeps_row(self):
        attachment = self.attach(TestCaseFactory())
        self.container.fail_with(DOWN, ops=["exists"])

        with self.assertNoLogs("lumin8_storage.leftover"):
            with self.assertLogs("lumin8_storage", "ERROR"):
                result = self.remove(attachment)

        self.assertEqual(result["error"]["message"], UNAVAILABLE_MESSAGE)
        self.assertTrue(Attachment.objects.filter(pk=attachment.pk).exists())


class TolerantParentDeleteTestCase(DeleteTestMixin, TestCase):
    @parameterized.expand(
        [
            ("TestPlan", TestPlanFactory),
            ("TestCase", TestCaseFactory),
            ("TestRun", TestRunFactory),
            ("TestExecution", TestExecutionFactory),
            ("Bug", BugFactory),
        ]
    )
    def test_parent_deleted_during_outage(self, _name, factory):
        parent = factory()
        first = self.attach(parent, "one.txt")
        second = self.attach(parent, "two.txt")
        self.container.fail_with(DOWN)

        with self.assertLogs("lumin8_storage.leftover", "ERROR") as logs:
            parent.delete()

        self.assertFalse(type(parent).objects.filter(pk=parent.pk).exists())
        self.assertFalse(
            Attachment.objects.filter(pk__in=[first.pk, second.pk]).exists()
        )
        joined = "\n".join(logs.output)
        self.assertIn(f"leftover blob: {first.attachment_file.name}", joined)
        self.assertIn(f"leftover blob: {second.attachment_file.name}", joined)

    def test_parent_delete_removes_blobs_when_azure_ok(self):
        parent = TestCaseFactory()
        attachment = self.attach(parent)

        with self.assertNoLogs("lumin8_storage.leftover"):
            parent.delete()

        self.assertNotIn(attachment.attachment_file.name, self.container.blobs)

    def test_upstream_receivers_replaced(self):
        # ready() already swapped them: a second swap finds no upstream receiver
        with self.assertLogs("lumin8_storage", "ERROR"):
            result = install_tolerant_receivers()
        self.assertEqual(set(result), {s.__name__ for s in attachment_senders()})
        self.assertNotIn(True, result.values())
