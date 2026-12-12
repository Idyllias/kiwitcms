# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from lumin8_auth.models import ServiceAccount
from lumin8_auth.tests.fakes import AuthTestMixin, principal_headers

User = get_user_model()
WRONG = "Wrong username or password"


def rpc(client, method, params, **extra):
    r = client.post(
        "/json-rpc/",
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
        content_type="application/json",
        **extra
    )
    return r.json()


class ApiAuthTests(AuthTestMixin, TestCase):
    def login(self, user, password, **extra):
        return rpc(self.client, "Auth.login", [user, password], **extra)

    def assert_refused(self, result):
        self.assertIn("error", result, result)
        self.assertEqual(result["error"]["message"], WRONG)

    def refused_reason(self, username, password):
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            self.assert_refused(self.login(username, password))
        line = [line for line in logs.output if "api_login_refused" in line][0]
        return line.split("reason=")[1].split()[0]

    def test_service_account_logs_in_and_calls_api(self):
        _, pw = self.make_service_account("ci")
        result = self.login("ci", pw)
        self.assertIn("result", result, result)
        r = rpc(self.client, "TestRun.filter", [{}])
        self.assertNotIn("error", r, r)

    def test_person_refused_with_usable_password(self):
        user = self.make_user("p")
        user.set_password("secret-pass-1")
        user.save()
        self.make_link(user)
        self.assertEqual(
            self.refused_reason("p", "secret-pass-1"), "not_service_account"
        )
        self.assertEqual(self.refused_reason("nobody", "x"), "not_service_account")

    def test_other_refusals(self):
        user, pw = self.make_service_account("ci")
        self.assertEqual(self.refused_reason("ci", "wrong"), "bad_password")
        user.serviceaccount.password_expires_at = timezone.now() - timedelta(days=1)
        user.serviceaccount.save()
        self.assertEqual(self.refused_reason("ci", pw), "expired")
        user.serviceaccount.password_expires_at = None
        user.serviceaccount.save()
        user.groups.add(self.admin_group)
        self.assertEqual(self.refused_reason("ci", pw), "admin_rights")
        user.groups.remove(self.admin_group)
        user.is_superuser = True
        user.save()
        self.assertEqual(self.refused_reason("ci", pw), "admin_rights")
        user.is_superuser = False
        user.is_active = False
        user.save()
        self.assertEqual(self.refused_reason("ci", pw), "disabled")

    def test_rotation_ends_sessions_and_old_password(self):
        from lumin8_auth import services

        user, old = self.make_service_account("ci")
        self.login("ci", old)
        new = services.rotate_service_account(user.serviceaccount)
        r = rpc(self.client, "TestRun.filter", [{}])
        self.assertIn("error", r)
        self.assert_refused(self.login("ci", old))
        self.assertIn("result", self.login("ci", new))

    def test_service_account_session_not_valid_on_web_path(self):
        _, pw = self.make_service_account("ci")
        self.login("ci", pw)
        r = self.client.get("/")
        self.assertEqual(r.status_code, 403)

    def test_headers_ignored_on_api(self):
        user = self.make_user("p")
        oid = self.make_link(user)
        r = rpc(self.client, "TestRun.filter", [{}], **principal_headers(oid))
        self.assertIn("error", r)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_web_session_can_call_rpc(self):
        user = self.make_user("p", groups=[self.tester])
        oid = self.make_link(user)
        self.client.get("/", **principal_headers(oid))
        r = rpc(self.client, "TestRun.filter", [{}])
        self.assertNotIn("error", r, r)

    def test_authenticate_on_web_path_returns_none(self):
        from django.contrib.auth import authenticate
        from django.test import RequestFactory

        _, pw = self.make_service_account("ci")
        request = RequestFactory().post("/accounts/login/")
        self.assertIsNone(authenticate(request, username="ci", password=pw))
        self.assertIsNone(authenticate(None, username="ci", password=pw))

    def test_session_checks(self):
        user, pw = self.make_service_account("ci")
        self.login("ci", pw)
        ServiceAccount.objects.filter(pk=user.serviceaccount.pk).update(
            password_expires_at=timezone.now() - timedelta(minutes=1)
        )
        r = rpc(self.client, "TestRun.filter", [{}])
        self.assertIn("error", r)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_last_used_updated_at_most_every_five_minutes(self):
        user, pw = self.make_service_account("ci")
        self.login("ci", pw)
        stamp = ServiceAccount.objects.get(user=user).last_used_at
        rpc(self.client, "TestRun.filter", [{}])
        self.assertEqual(ServiceAccount.objects.get(user=user).last_used_at, stamp)
        ServiceAccount.objects.filter(user=user).update(
            last_used_at=timezone.now() - timedelta(minutes=6)
        )
        rpc(self.client, "TestRun.filter", [{}])
        self.assertGreater(
            ServiceAccount.objects.get(user=user).last_used_at,
            timezone.now() - timedelta(minutes=1),
        )

    def test_pre_switch_session_is_anonymous(self):
        user = self.make_user("old", groups=[self.tester])
        self.client.force_login(
            user, backend="django.contrib.auth.backends.ModelBackend"
        )
        r = rpc(self.client, "TestRun.filter", [{}])
        self.assertIn("error", r)

    def test_probe_off_ends_person_session_not_service_account(self):
        user = self.make_user("p", groups=[self.tester])
        oid = self.make_link(user)
        self.client.get("/", **principal_headers(oid))
        self.probe.return_value = False
        self.assertIn("error", rpc(self.client, "TestRun.filter", [{}]))
        self.assertNotIn("_auth_user_id", self.client.session)
        self.probe.return_value = True
        _, pw = self.make_service_account("ci")
        self.login("ci", pw)
        self.probe.return_value = False
        self.assertNotIn("error", rpc(self.client, "TestRun.filter", [{}]))
