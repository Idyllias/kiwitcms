# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import json
from datetime import timedelta

from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from lumin8_auth import conf, throttle
from lumin8_auth.models import ApiLoginBlock, ApiLoginFailure
from lumin8_auth.tests.fakes import AuthTestMixin

ENV = {
    "LUMIN8_AUTH_MODE": "entra",
    "LUMIN8_ENTRA_TENANT_ID": "11111111-1111-1111-1111-111111111111",
    "LUMIN8_AUTH_PUBLIC_URL": "https://kiwi.test",
}


def request(xff=None, remote="10.0.0.1"):
    extra = {"REMOTE_ADDR": remote}
    if xff is not None:
        extra["HTTP_X_FORWARDED_FOR"] = xff
    return RequestFactory().post("/json-rpc/", **extra)


class ClientAddressTests(TestCase):
    def addr(self, hops, **kw):
        cfg = conf.load({**ENV, "LUMIN8_AUTH_TRUSTED_PROXY_HOPS": str(hops)}, True)
        with override_settings(LUMIN8_AUTH=cfg):
            return throttle.client_address(request(**kw))

    def test_hops(self):
        self.assertEqual(self.addr(1, xff="1.1.1.1, 2.2.2.2"), "2.2.2.2")
        self.assertEqual(self.addr(2, xff="1.1.1.1, 2.2.2.2"), "1.1.1.1")
        self.assertEqual(self.addr(0, xff="1.1.1.1"), "10.0.0.1")

    def test_fallbacks(self):
        self.assertEqual(self.addr(1, xff="not-an-ip"), "10.0.0.1")
        self.assertEqual(self.addr(1), "10.0.0.1")
        self.assertEqual(self.addr(3, xff="1.1.1.1"), "10.0.0.1")


class BlockTests(AuthTestMixin, TestCase):
    def login(self, user, password, ip):
        return self.client.post(
            "/json-rpc/",
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "Auth.login",
                    "params": [user, password],
                }
            ),
            content_type="application/json",
            HTTP_X_FORWARDED_FOR=ip,
        ).json()

    def test_block_after_ten_failures(self):
        user, pw = self.make_service_account("ci")
        for _ in range(9):
            self.login("ci", "bad", "203.0.113.9")
        self.assertFalse(ApiLoginBlock.objects.exists())
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            self.login("ci", "bad", "203.0.113.9")
        self.assertTrue(any("api_address_blocked" in line for line in logs.output))
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            self.assertIn("error", self.login("ci", pw, "203.0.113.9"))
        self.assertTrue(any("reason=blocked" in line for line in logs.output))
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertIn("result", self.login("ci", pw, "198.51.100.7"))

    def test_unblocked_after_window_and_pruned(self):
        _, pw = self.make_service_account("ci")
        for _ in range(10):
            self.login("ci", "bad", "203.0.113.9")
        ApiLoginBlock.objects.update(
            blocked_until=timezone.now() - timedelta(seconds=1)
        )
        ApiLoginFailure.objects.update(at=timezone.now() - timedelta(minutes=16))
        self.assertIn("result", self.login("ci", pw, "203.0.113.9"))
        self.assertFalse(ApiLoginBlock.objects.exists())
        self.login("ci", "bad", "203.0.113.9")
        self.assertEqual(ApiLoginFailure.objects.count(), 1)
