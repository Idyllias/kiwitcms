# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from lumin8_auth import services
from lumin8_auth.models import DirectoryLink
from lumin8_auth.tests.fakes import AuthTestMixin, principal_headers

User = get_user_model()
BASE = "/lumin8_auth/access/service-accounts/"


class ServiceAccountPageTests(AuthTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = self.make_admin()
        self.h = self.admin_headers(self.admin)

    def create(self, **data):
        payload = {
            "name": "ci",
            "groups": [self.tester.pk],
            "expires": "2099-01-01",
            **data,
        }
        return self.client.post(BASE + "new/", payload, **self.h)

    def test_password_shown_once(self):
        r = self.create()
        self.assertContains(r, "This password will not be shown again")
        self.assertEqual(r["Cache-Control"], "no-store")
        password = r.context["password"]
        self.assertGreaterEqual(len(password), 43)
        user = User.objects.get(username="ci")
        self.assertNotEqual(user.password, password)
        self.assertTrue(user.check_password(password))
        sa = user.serviceaccount
        for page in (f"{BASE}{sa.pk}/", "/lumin8_auth/access/"):
            self.assertNotContains(self.client.get(page, **self.h), password)
        self.assertNotIn(password, str(list(self.client.session.items())))

    def test_expiry_defaults(self):
        user, _ = services.create_service_account("d", [self.tester])
        delta = user.serviceaccount.password_expires_at - timezone.now()
        self.assertAlmostEqual(delta.days, 365, delta=1)
        user, _ = services.create_service_account("n", [self.tester], expires_at=None)
        self.assertIsNone(user.serviceaccount.password_expires_at)
        self.create(name="never", no_expiry="on", expires="")
        self.assertIsNone(
            User.objects.get(username="never").serviceaccount.password_expires_at
        )

    def test_admin_group_and_name_clash_refused(self):
        r = self.create(groups=[self.admin_group.pk])
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.filter(username="ci").exists())
        r = self.create(name="BOSS")
        self.assertContains(r, "already exists")
        with self.assertRaises(ValidationError):
            services.create_service_account("x", [self.admin_group])

    def test_disable_enable_rotate(self):
        user, old = self.make_service_account("ci")
        sa = user.serviceaccount
        self.client.post(f"{BASE}{sa.pk}/", {"action": "disable"}, **self.h)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.client.post(f"{BASE}{sa.pk}/", {"action": "enable"}, **self.h)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        before = sa.password_rotated_at
        r = self.client.post(
            f"{BASE}{sa.pk}/rotate/", {"expires": "2099-01-01"}, **self.h
        )
        new = r.context["password"]
        user.refresh_from_db()
        sa.refresh_from_db()
        self.assertTrue(user.check_password(new))
        self.assertFalse(user.check_password(old))
        self.assertGreater(sa.password_rotated_at, before)

    def test_delete(self):
        user, _ = self.make_service_account("free")
        self.client.post(f"{BASE}{user.serviceaccount.pk}/delete/", **self.h)
        self.assertFalse(User.objects.filter(username="free").exists())
        owner, _ = self.make_service_account("owner")
        from tcms.tests.factories import TestRunFactory

        TestRunFactory(manager=owner)
        r = self.client.post(
            f"{BASE}{owner.serviceaccount.pk}/delete/", follow=True, **self.h
        )
        self.assertContains(r, "Account owns records; disable it instead")
        self.assertTrue(User.objects.filter(username="owner").exists())

    def test_flags_on_access_tab(self):
        soon, _ = self.make_service_account(
            "soon", expires=timezone.now() + timedelta(days=3)
        )
        risky, _ = self.make_service_account("risky")
        risky.groups.add(self.admin_group)
        r = self.client.get("/lumin8_auth/access/", **self.h)
        self.assertContains(r, "Expires within 14 days")
        self.assertContains(r, "Has administrator rights")

    def test_non_admin_gets_403(self):
        user, _ = self.make_service_account("ci")
        tester = self.make_user("t", groups=[self.tester])
        th = principal_headers(self.make_link(tester))
        for path in (BASE + "new/", f"{BASE}{user.serviceaccount.pk}/"):
            self.assertEqual(self.client.get(path, **th).status_code, 403)
        for path in (
            f"{BASE}{user.serviceaccount.pk}/rotate/",
            f"{BASE}{user.serviceaccount.pk}/delete/",
        ):
            self.assertEqual(self.client.post(path, **th).status_code, 403)

    def test_never_linked_to_a_directory_identity(self):
        user, _ = self.make_service_account("ci")
        from lumin8_auth.principal import Principal
        from lumin8_auth.tests.fakes import TENANT

        with self.assertRaises(ValidationError):
            services.bootstrap_admin(
                Principal(TENANT, "33333333-3333-3333-3333-333333333333", "", ""),
                username="ci",
            )
        link = DirectoryLink(
            user=user,
            tenant_id=TENANT,
            object_id="33333333-3333-3333-3333-333333333333",
        )
        with self.assertRaises(ValidationError):
            link.clean()


class ServiceAccountCommandTests(AuthTestMixin, TestCase):
    def run_cmd(self, *args):
        out, err = StringIO(), StringIO()
        try:
            call_command("lumin8_service_account", *args, stdout=out, stderr=err)
            return 0, out.getvalue(), err.getvalue()
        except SystemExit as e:
            return e.code, out.getvalue(), err.getvalue()

    def test_lifecycle(self):
        code, out, err = self.run_cmd(
            "create", "ci", "--group", "Tester", "--expires", "never"
        )
        self.assertEqual(code, 0)
        password = out.strip()
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertTrue(User.objects.get(username="ci").check_password(password))
        code, out, _ = self.run_cmd("rotate", "ci")
        self.assertNotEqual(out.strip(), password)
        self.assertEqual(self.run_cmd("disable", "ci")[0], 0)
        self.assertFalse(User.objects.get(username="ci").is_active)
        self.assertEqual(self.run_cmd("enable", "ci")[0], 0)
        self.assertIn("ci\tactive", self.run_cmd("list")[1])
        self.assertEqual(self.run_cmd("delete", "ci")[0], 0)

    def test_administrator_group_refused(self):
        code, out, err = self.run_cmd("create", "bad", "--group", "Administrator")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
