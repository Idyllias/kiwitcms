# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings

from lumin8_auth import conf
from lumin8_auth.tests.fakes import AuthTestMixin, principal_headers

User = get_user_model()


def dev(groups="Tester"):
    cfg = conf.load(
        {
            "LUMIN8_AUTH_MODE": "dev",
            "LUMIN8_DEV_USER_EMAIL": "dev@x.test",
            "LUMIN8_DEV_USER_GROUPS": groups,
        },
        True,
    )
    return override_settings(LUMIN8_AUTH=cfg)


class DevModeTests(AuthTestMixin, TestCase):
    def test_fake_user_created_with_groups(self):
        with dev():
            r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        user = User.objects.get(username="dev@x.test")
        self.assertFalse(user.has_usable_password())
        self.assertEqual([g.name for g in user.groups.all()], ["Tester"])
        self.assertFalse(self.probe.called)

    def test_superuser_and_regroup(self):
        with dev("superuser"):
            self.client.get("/")
        user = User.objects.get(username="dev@x.test")
        self.assertTrue(user.is_superuser)
        with dev("Tester,Administrator"):
            self.client.get("/")
        user.refresh_from_db()
        self.assertFalse(user.is_superuser)
        self.assertEqual(
            {g.name for g in user.groups.all()}, {"Tester", "Administrator"}
        )

    def test_unknown_group(self):
        with dev("Nope"), self.assertRaises(ImproperlyConfigured) as ctx:
            self.client.get("/")
        self.assertEqual(
            str(ctx.exception),
            "LUMIN8_DEV_USER_GROUPS names a group that does not exist: Nope",
        )

    def test_headers_ignored_and_logout_destination(self):
        with dev():
            self.client.get(
                "/",
                **principal_headers(
                    "22222222-2222-2222-2222-222222222222", email="x@x.test"
                )
            )
            self.assertFalse(User.objects.filter(username="x@x.test").exists())
            r = self.client.post("/accounts/logout/")
        self.assertEqual(r["Location"], "/lumin8_auth/signed-out/")

    def test_password_pages_redirect(self):
        with dev():
            r = self.client.get("/accounts/login/?next=/plan/search/")
        self.assertEqual(r["Location"], "/plan/search/")
