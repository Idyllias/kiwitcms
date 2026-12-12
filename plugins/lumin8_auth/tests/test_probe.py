# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
from unittest import mock

import requests
from django.test import SimpleTestCase

from lumin8_auth import probe

TENANT = "11111111-1111-1111-1111-111111111111"


def response(status, location=""):
    r = mock.Mock()
    r.status_code = status
    r.headers = {"Location": location} if location else {}
    return r


GOOD = f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize?x=1"


class ProbeTests(SimpleTestCase):
    def setUp(self):
        probe.reset()
        self.addCleanup(probe.reset)

    def run_probe(self, get):
        with mock.patch("lumin8_auth.probe.requests.get", get):
            return probe.is_platform_auth_on()

    def test_on(self):
        get = mock.Mock(return_value=response(302, GOOD))
        self.assertTrue(self.run_probe(get))
        args, kwargs = get.call_args
        self.assertEqual(args[0], "https://kiwi.test/.auth/login/aad")
        self.assertIs(kwargs["allow_redirects"], False)
        self.assertEqual(kwargs["timeout"], 3)

    def test_other_tenant_is_off(self):
        loc = "https://login.microsoftonline.com/99999999-9999-9999-9999-999999999999/x"
        self.assertFalse(self.run_probe(mock.Mock(return_value=response(302, loc))))

    def test_other_failures_are_off(self):
        for get in (
            mock.Mock(return_value=response(200)),
            mock.Mock(side_effect=requests.Timeout()),
            mock.Mock(side_effect=requests.ConnectionError()),
        ):
            probe.reset()
            self.assertFalse(self.run_probe(get))

    def test_ttls(self):
        get = mock.Mock(return_value=response(302, GOOD))
        with mock.patch("lumin8_auth.probe.time.monotonic") as clock:
            clock.return_value = 1000.0
            self.assertTrue(self.run_probe(get))
            clock.return_value = 1299.0
            self.run_probe(get)
            self.assertEqual(get.call_count, 1)
            clock.return_value = 1301.0
            self.run_probe(get)
            self.assertEqual(get.call_count, 2)

        probe.reset()
        get = mock.Mock(return_value=response(500))
        with mock.patch("lumin8_auth.probe.time.monotonic") as clock:
            clock.return_value = 1000.0
            self.assertFalse(self.run_probe(get))
            clock.return_value = 1029.0
            self.run_probe(get)
            self.assertEqual(get.call_count, 1)
            clock.return_value = 1031.0
            self.run_probe(get)
            self.assertEqual(get.call_count, 2)

    def test_forged_host_does_not_change_target(self):
        get = mock.Mock(return_value=response(302, GOOD))
        self.run_probe(
            get
        )  # the probe takes no request, so no Host header can reach it
        self.assertEqual(get.call_args[0][0], "https://kiwi.test/.auth/login/aad")
