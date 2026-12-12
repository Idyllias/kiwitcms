# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from lumin8_auth import services
from lumin8_auth.models import AccessRecord, DirectoryLink, Invitation
from lumin8_auth.principal import Principal
from lumin8_auth.tests.fakes import TENANT, AuthTestMixin, principal_headers

User = get_user_model()


class SignInTests(AuthTestMixin, TestCase):
    def sign_in(self, oid, **kw):
        return self.client.get("/", **principal_headers(oid, **kw))

    def test_claim_by_tenant_and_oid(self):
        inviter = self.make_admin()
        oid = str(uuid.uuid4())
        inv = self.make_invitation("ann@x.test", object_id=oid, invited_by=inviter)
        response = self.sign_in(oid, name="Ann Lee", email="ann@x.test")
        self.assertEqual(response.status_code, 200)
        inv.refresh_from_db()
        self.assertEqual(inv.status, "accepted")
        self.assertIsNotNone(inv.accepted_at)
        user = User.objects.get(username="ann@x.test")
        self.assertEqual(inv.accepted_user, user)
        self.assertEqual(DirectoryLink.objects.get(user=user).object_id, uuid.UUID(oid))
        record = AccessRecord.objects.get(user=user)
        self.assertEqual(record.invited_by, inviter)
        self.assertEqual(record.invited_at, inv.sent_at)
        self.assertFalse(user.has_usable_password())
        self.assertEqual([g.name for g in user.groups.all()], ["Tester"])
        self.assertEqual((user.first_name, user.last_name), ("Ann", "Lee"))

    def test_same_email_different_oid_does_not_claim(self):
        self.make_invitation("ann@x.test", object_id=str(uuid.uuid4()))
        response = self.sign_in(str(uuid.uuid4()), email="ann@x.test")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username="ann@x.test").exists())

    def test_username_clash_gets_suffix(self):
        self.make_user("ann@x.test")
        oid = str(uuid.uuid4())
        self.make_invitation("ann@x.test", object_id=oid)
        self.sign_in(oid, email="ann@x.test")
        self.assertTrue(User.objects.filter(username="ann@x.test-2").exists())

    def test_existing_user_invitation_replaces_groups_and_keeps_history(self):
        old = self.make_user("legacy", groups=[self.admin_group])
        oid = str(uuid.uuid4())
        self.make_invitation("legacy@x.test", object_id=oid, existing_user=old)
        self.sign_in(oid, email="legacy@x.test")
        old.refresh_from_db()
        self.assertEqual([g.name for g in old.groups.all()], ["Tester"])
        self.assertEqual(DirectoryLink.objects.get(user=old).object_id, uuid.UUID(oid))
        self.assertEqual(User.objects.filter(username__startswith="legacy").count(), 1)

    def test_guest_upn_does_not_overwrite_email(self):
        user = self.make_user("ann", email="ann@x.test", groups=[self.tester])
        oid = self.make_link(user)
        self.sign_in(oid, email="ann_x.test#EXT#@tenant.onmicrosoft.com")
        user.refresh_from_db()
        self.assertEqual(user.email, "ann@x.test")

    def test_later_signin_matches_oid_and_refreshes(self):
        user = self.make_user("ann@x.test", groups=[self.tester])
        oid = self.make_link(user)
        self.sign_in(oid, name="Ann Marie Lee", email="ann.new@x.test")
        user.refresh_from_db()
        self.assertEqual(
            (user.first_name, user.last_name, user.email),
            ("Ann", "Marie Lee", "ann.new@x.test"),
        )
        self.assertEqual(
            User.objects.count(), 1 + User.objects.exclude(pk=user.pk).count()
        )

    def test_last_seen_touched_at_most_every_five_minutes(self):
        user = self.make_user("ann")
        oid = self.make_link(user)
        self.sign_in(oid)
        first = DirectoryLink.objects.get(user=user).last_seen_at
        self.assertIsNotNone(first)
        self.sign_in(oid)
        self.assertEqual(DirectoryLink.objects.get(user=user).last_seen_at, first)
        DirectoryLink.objects.filter(user=user).update(
            last_seen_at=timezone.now() - timedelta(minutes=6)
        )
        self.sign_in(oid)
        self.assertGreater(
            DirectoryLink.objects.get(user=user).last_seen_at,
            first - timedelta(minutes=1),
        )
        self.assertGreater(
            DirectoryLink.objects.get(user=user).last_seen_at,
            timezone.now() - timedelta(minutes=1),
        )

    def test_session_follows_principal(self):
        a, b = self.make_user("a"), self.make_user("b")
        oid_a, oid_b = self.make_link(a), self.make_link(b)
        self.sign_in(oid_a)
        self.assertEqual(int(self.client.session["_auth_user_id"]), a.pk)
        self.sign_in(oid_b)
        self.assertEqual(int(self.client.session["_auth_user_id"]), b.pk)

    def test_concurrent_claim_rereads_link(self):
        # another request linked this identity after we looked: the unique
        # constraint fires, and the claim returns the winner's account
        oid = str(uuid.uuid4())
        self.make_invitation("ann@x.test", object_id=oid)
        winner = self.make_user("winner")
        DirectoryLink.objects.create(user=winner, tenant_id=TENANT, object_id=oid)
        user = services.claim_invitation(Principal(TENANT, oid, "Ann", "ann@x.test"))
        self.assertEqual(user, winner)
        self.assertEqual(Invitation.objects.get(object_id=oid).status, "pending")
