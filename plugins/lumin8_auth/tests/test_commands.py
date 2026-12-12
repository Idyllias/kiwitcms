# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings

from lumin8_auth import conf
from lumin8_auth.tests.fakes import FakeGraphClient, AuthTestMixin


class CheckAuthTests(AuthTestMixin, TestCase):
    def run_check(self):
        out = StringIO()
        try:
            call_command("lumin8_check_auth", stdout=out)
            return 0, out.getvalue()
        except SystemExit as e:
            return e.code, out.getvalue()

    def test_all_ok(self):
        self.make_admin()
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("OK"), 6)

    def test_probe_off(self):
        self.make_admin()
        self.probe.return_value = False
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("2. probe: FAIL", out)

    def test_missing_role(self):
        self.make_admin()
        FakeGraphClient.roles = {"User.ReadBasic.All"}
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("4. graph roles: FAIL missing User.Invite.All", out)

    def test_no_admin(self):
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("6. administrator: FAIL", out)

    def test_mode_off_still_runs_graph_checks(self):
        self.make_admin()
        with override_settings(
            LUMIN8_AUTH=conf.load(
                {
                    "LUMIN8_AUTH_MODE": "off",
                    "LUMIN8_GRAPH_CLIENT": "lumin8_auth.tests.fakes.FakeGraphClient",
                },
                True,
            )
        ):
            code, out = self.run_check()
        self.assertIn("3. graph token: OK", out)
        self.assertIn("4. graph roles: OK", out)

    def test_never_prints_a_token(self):
        self.make_admin()
        FakeGraphClient.roles = {"secret-looking-role"}
        _, out = self.run_check()
        self.assertNotIn("eyJ", out)
