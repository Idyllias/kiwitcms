# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from lumin8_auth import graph, services
from lumin8_auth.models import Invitation
from lumin8_auth.tests.fakes import FakeGraphClient, AuthTestMixin

User = get_user_model()


class InviteServiceTests(AuthTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = self.make_admin()

    def invite(self, email="new@x.test", **kw):
        return services.invite(
            email,
            kw.pop("name", ""),
            kw.pop("groups", [self.tester]),
            actor=self.admin,
            **kw,
        )

    def test_member_needs_no_graph_invite(self):
        person = FakeGraphClient.add_person("new@x.test", "New One")
        inv = self.invite()
        self.assertEqual((inv.kind, str(inv.object_id)), ("member", person.id))
        self.assertEqual(FakeGraphClient.invites, [])

    def test_outside_address_becomes_guest(self):
        inv = self.invite("out@y.test", name="Out Side")
        self.assertEqual(inv.kind, "guest")
        self.assertEqual(FakeGraphClient.invites, [("out@y.test", "Out Side")])
        self.assertEqual(str(inv.object_id), FakeGraphClient.people["out@y.test"].id)

    def test_rejection_and_unavailable_create_nothing(self):
        for exc in (
            graph.DirectoryRejected("bad domain"),
            graph.DirectoryUnavailable("down"),
        ):
            FakeGraphClient.fail_with(exc)
            with self.assertRaises(type(exc)):
                self.invite("x@y.test")
        self.assertEqual(Invitation.objects.count(), 0)

    def test_duplicates_refused(self):
        FakeGraphClient.add_person("dup@x.test")
        self.invite("dup@x.test")
        with self.assertRaises(ValidationError):
            self.invite("DUP@x.test")

    def test_linked_identity_refused(self):
        person = FakeGraphClient.add_person("l@x.test")
        self.make_link(self.make_user("l"), person.id)
        with self.assertRaises(ValidationError):
            self.invite("l@x.test")

    def test_groups_required(self):
        with self.assertRaises(ValidationError):
            services.invite("a@x.test", "", [], actor=self.admin)

    def test_existing_account_rules(self):
        bad = {
            "inactive": self.make_user("i", is_active=False),
            "linked": self.make_user("k"),
            "service_account": self.make_service_account("sa")[0],
        }
        self.make_link(bad["linked"])
        for user in bad.values():
            with self.assertRaises(ValidationError):
                self.invite("a@x.test", existing_user=user)
        taken = self.make_user("t")
        self.make_invitation("t@x.test", existing_user=taken)
        with self.assertRaises(ValidationError):
            self.invite("a@x.test", existing_user=taken)

    def test_two_users_sharing_email_are_both_offered(self):
        a = self.make_user("a", email="same@x.test")
        b = self.make_user("b", email="same@x.test")
        offered = set(services.linkable_users())
        self.assertTrue({a, b} <= offered)

    def test_resend_and_cancel(self):
        inv = self.invite("r@y.test")
        Invitation.objects.filter(pk=inv.pk).update(
            sent_at=timezone.now() - timedelta(days=3),
            expires_at=timezone.now() + timedelta(days=1),
        )
        inv.refresh_from_db()
        services.resend(inv, self.admin)
        inv.refresh_from_db()
        self.assertGreater(inv.expires_at, timezone.now() + timedelta(days=29))
        self.assertEqual(len(FakeGraphClient.invites), 2)
        services.cancel(inv, self.admin)
        inv.refresh_from_db()
        self.assertEqual(inv.status, "cancelled")
        with self.assertRaises(ValidationError):
            services.cancel(inv, self.admin)

    def test_expiry_command(self):
        inv = self.make_invitation("e@x.test")
        Invitation.objects.filter(pk=inv.pk).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        from io import StringIO

        out = StringIO()
        call_command("lumin8_expire_invitations", stdout=out)
        self.assertIn("expired=1", out.getvalue())
        inv.refresh_from_db()
        self.assertEqual(inv.status, "expired")

    def test_audit_events(self):
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            inv = self.invite("a@y.test")
            services.resend(inv, self.admin)
            services.cancel(inv, self.admin)
        text = "\n".join(logs.output)
        for event in ("invite_sent", "invite_resent", "invite_cancelled"):
            self.assertIn(f"event={event}", text)
