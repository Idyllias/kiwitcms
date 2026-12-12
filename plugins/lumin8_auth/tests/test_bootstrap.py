# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import uuid
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings

from lumin8_auth import conf, middleware
from lumin8_auth.models import AccessRecord, DirectoryLink
from lumin8_auth.tests.fakes import TENANT, AuthTestMixin, principal_headers

User = get_user_model()
BOOT = str(uuid.uuid4())


def with_bootstrap(**extra):
    env = {
        "LUMIN8_AUTH_MODE": "entra",
        "LUMIN8_ENTRA_TENANT_ID": TENANT,
        "LUMIN8_AUTH_PUBLIC_URL": "https://kiwi.test",
        "LUMIN8_BOOTSTRAP_ADMIN_OID": BOOT,
        **extra,
    }
    return override_settings(LUMIN8_AUTH=conf.load(env, True))


class BootstrapTests(AuthTestMixin, TestCase):
    def test_first_signin_creates_superuser(self):
        with with_bootstrap(), self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            r = self.client.get(
                "/", **principal_headers(BOOT, name="Boss Man", email="boss@x.test")
            )
        self.assertEqual(r.status_code, 200)
        user = User.objects.get(username="boss@x.test")
        self.assertTrue(user.is_superuser and user.is_staff)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(
            DirectoryLink.objects.get(user=user).object_id, uuid.UUID(BOOT)
        )
        self.assertIsNone(AccessRecord.objects.get(user=user).invited_by)
        self.assertTrue(any("bootstrap_admin_linked" in line for line in logs.output))

    def test_existing_username_is_linked_and_promoted(self):
        old = self.make_user("legacy")
        with with_bootstrap(LUMIN8_BOOTSTRAP_ADMIN_USERNAME="legacy"):
            self.client.get("/", **principal_headers(BOOT, email="legacy@x.test"))
        old.refresh_from_db()
        self.assertTrue(old.is_superuser)
        self.assertEqual(DirectoryLink.objects.get(user=old).object_id, uuid.UUID(BOOT))

    def test_second_signin_is_idempotent(self):
        with with_bootstrap():
            for _ in range(2):
                self.client.get("/", **principal_headers(BOOT, email="boss@x.test"))
        self.assertEqual(DirectoryLink.objects.filter(object_id=BOOT).count(), 1)
        self.assertEqual(User.objects.filter(username="boss@x.test").count(), 1)

    def test_foreign_tenant_and_other_oid_refused(self):
        with with_bootstrap():
            r = self.client.get("/", **principal_headers(BOOT, tid=str(uuid.uuid4())))
            self.assertEqual(r.status_code, 403)
            r = self.client.get("/", **principal_headers(str(uuid.uuid4())))
            self.assertEqual(r.status_code, 403)

    def test_warning_once_when_no_admin_and_no_bootstrap(self):
        middleware.reset_warning()
        with self.assertLogs("lumin8_auth", "WARNING") as logs:
            self.client.get("/", **principal_headers(str(uuid.uuid4())))
            self.client.get("/", **principal_headers(str(uuid.uuid4())))
        warnings = [
            line for line in logs.output if "no administrator can sign in" in line
        ]
        self.assertEqual(len(warnings), 1)

    def test_no_warning_with_admin(self):
        self.make_admin()
        middleware.reset_warning()
        with self.assertNoLogs("lumin8_auth", "WARNING"):
            self.client.get("/", **principal_headers(str(uuid.uuid4())))

    def grant(self, *args):
        out, err = StringIO(), StringIO()
        try:
            call_command("lumin8_grant_admin", *args, stdout=out, stderr=err)
            return 0, out.getvalue()
        except SystemExit as e:
            return e.code, err.getvalue()

    def test_grant_admin_command(self):
        user = self.make_user("rec")
        oid = str(uuid.uuid4())
        code, out = self.grant("--oid", oid, "--username", "rec")
        self.assertEqual(code, 0)
        user.refresh_from_db()
        self.assertTrue(user.is_superuser)
        code, _ = self.grant("--oid", str(uuid.uuid4()))
        self.assertEqual(code, 0)
        self.assertEqual(self.grant("--oid", "nope")[0], 2)
