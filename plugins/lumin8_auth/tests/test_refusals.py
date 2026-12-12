# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from lumin8_auth.models import Invitation
from lumin8_auth.tests.fakes import AuthTestMixin, principal_headers

User = get_user_model()


class RefusalTests(AuthTestMixin, TestCase):
    def test_uninvited(self):
        before = User.objects.count()
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            r = self.client.get(
                "/",
                **principal_headers(str(uuid.uuid4()), name="Zed Z", email="zed@x.test")
            )
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "Zed Z", status_code=403)
        self.assertContains(r, "zed@x.test", status_code=403)
        self.assertNotContains(r, 'id="navbar"', status_code=403)
        self.assertEqual(User.objects.count(), before)
        self.assertTrue(
            any(
                "signin_refused" in line and "reason=not_invited" in line
                for line in logs.output
            )
        )

    def test_removed_user_and_session_ended(self):
        user = self.make_user("ann")
        oid = self.make_link(user)
        self.assertEqual(
            self.client.get("/", **principal_headers(oid)).status_code, 200
        )
        user.is_active = False
        user.save()
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            r = self.client.get("/", **principal_headers(oid))
        self.assertEqual(r.status_code, 403)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(any("reason=removed" in line for line in logs.output))

    def test_foreign_tenant(self):
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            r = self.client.get(
                "/", **principal_headers(str(uuid.uuid4()), tid=str(uuid.uuid4()))
            )
        self.assertEqual(r.status_code, 403)
        self.assertTrue(any("reason=foreign_tenant" in line for line in logs.output))

    def test_bad_principal(self):
        oid = str(uuid.uuid4())
        cases = [
            {},
            principal_headers(oid, idp="google"),
            principal_headers(oid, id_=str(uuid.uuid4())),
            {"HTTP_X_MS_CLIENT_PRINCIPAL": "%%%"},
        ]
        for meta in cases:
            with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
                r = self.client.get("/", **meta)
            self.assertEqual(r.status_code, 403)
            self.assertTrue(any("reason=bad_principal" in line for line in logs.output))

    def test_probe_off_refuses_forged_admin_and_ends_session(self):
        admin = self.make_admin()
        headers = self.admin_headers(admin)
        self.assertEqual(self.client.get("/", **headers).status_code, 200)
        self.probe.return_value = False
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            r = self.client.get("/", **headers)
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(any("identity_untrusted" in line for line in logs.output))

    def test_cannot_claim_by_email_or_with_other_oid(self):
        inv = self.make_invitation("a@x.test", object_id=str(uuid.uuid4()))
        self.assertEqual(
            self.client.get(
                "/", **principal_headers(str(uuid.uuid4()), email="b@x.test")
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                "/", **principal_headers(str(uuid.uuid4()), email="a@x.test")
            ).status_code,
            403,
        )
        inv.refresh_from_db()
        self.assertEqual(inv.status, "pending")

    def test_cancelled_and_expired_not_claimable(self):
        oid1, oid2 = str(uuid.uuid4()), str(uuid.uuid4())
        self.make_invitation("c@x.test", object_id=oid1, status="cancelled")
        expired = self.make_invitation("e@x.test", object_id=oid2)
        Invitation.objects.filter(pk=expired.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.assertEqual(
            self.client.get("/", **principal_headers(oid1)).status_code, 403
        )
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            self.assertEqual(
                self.client.get("/", **principal_headers(oid2)).status_code, 403
            )
        expired.refresh_from_db()
        self.assertEqual(expired.status, "expired")
        self.assertTrue(any("invite_expired" in line for line in logs.output))

    def test_signout_button_on_no_access_page(self):
        r = self.client.get("/", **principal_headers(str(uuid.uuid4())))
        self.assertContains(r, 'action="/accounts/logout/"', status_code=403)
        r = self.client.post(
            "/accounts/logout/", **principal_headers(str(uuid.uuid4()))
        )
        self.assertEqual(r.status_code, 302)
