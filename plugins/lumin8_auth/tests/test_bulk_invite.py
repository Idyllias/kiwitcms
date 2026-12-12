# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import json
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from lumin8_auth import graph, services
from lumin8_auth.models import Invitation
from lumin8_auth.tests.fakes import AuthTestMixin, FakeGraphClient


def run(*args, **kw):
    out, err = StringIO(), StringIO()
    try:
        call_command("lumin8_bulk_invite", *args, stdout=out, stderr=err, **kw)
        code = 0
    except SystemExit as exit_:
        code = exit_.code
    return code, out.getvalue(), err.getvalue()


class BulkTests(AuthTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = self.make_admin()
        self.a = self.make_user("a", groups=[self.tester])
        self.b = self.make_user("b", groups=[self.tester])
        self.noemail = self.make_user("n", email="")
        User = self.a.__class__
        User.objects.filter(pk=self.noemail.pk).update(email="")
        self.sa, _ = self.make_service_account("svc")

    def test_eligibility(self):
        eligible, not_invitable = services.bulk_candidates()
        self.assertEqual({u.username for u in eligible}, {"a", "b"})
        self.assertEqual(
            [(u.username, r) for u, r in not_invitable], [("n", "no_valid_email")]
        )

    def post_batch(self, ids):
        return self.client.post(
            "/lumin8_auth/access/bulk-invite/batch/",
            json.dumps({"user_ids": ids, "groups_mode": "keep"}),
            content_type="application/json",
            **self.admin_headers(self.admin),
        )

    def test_batch_endpoint(self):
        r = self.post_batch([self.a.pk, self.b.pk])
        data = r.json()
        self.assertEqual(len(data["sent"]), 2)
        inv = Invitation.objects.get(existing_user=self.a)
        self.assertEqual(list(inv.groups.all()), [self.tester])
        again = self.post_batch([self.a.pk, self.b.pk]).json()
        self.assertEqual(len(again["sent"]), 0)
        self.assertEqual({s["reason"] for s in again["skipped"]}, {"already_invited"})
        self.assertEqual(self.post_batch(list(range(1, 22))).status_code, 400)
        self.assertEqual(self.post_batch(["x"]).status_code, 400)

    def test_graph_failure_for_one(self):
        class Flaky(FakeGraphClient):
            def lookup(self, email):
                if email.startswith("a@"):
                    raise graph.DirectoryRejected("nope")
                return super().lookup(email)

        graph.reset_client()
        graph._clients[services.current().graph_client] = Flaky()
        result = services.bulk_invite([self.a.pk, self.b.pk], self.admin)
        self.assertEqual([f["id"] for f in result["failed"]], [self.a.pk])
        self.assertEqual(result["failed"][0]["reason"], "nope")
        self.assertEqual([s["id"] for s in result["sent"]], [self.b.pk])

    def test_command(self):
        code, out, _ = run("--list")
        self.assertEqual(code, 0)
        self.assertIn("a\ta@x.test", out)
        self.assertIn("not invitable: n", out)
        self.assertEqual(Invitation.objects.count(), 0)
        code, out, _ = run("--dry-run", "--yes")
        self.assertEqual(Invitation.objects.count(), 0)
        self.assertEqual(FakeGraphClient.invites, [])
        code, out, _ = run("--yes", "--exclude", "b", "--actor", "boss")
        self.assertEqual(code, 0)
        self.assertIn("sent=1", out)
        self.assertEqual(Invitation.objects.get().invited_by, self.admin)
        code, out, _ = run("--yes")
        self.assertEqual(code, 0)
        self.assertIn("sent=1 skipped=0", out)  # a re-run only picks up what is left

    def test_exit_codes(self):
        FakeGraphClient.fail_with(graph.DirectoryRejected("no"))
        code, out, _ = run("--yes")
        self.assertEqual(code, 1)
        self.assertIn("failed=2", out)

    def test_missing_config_is_exit_2(self):
        from django.test import override_settings

        from lumin8_auth import conf

        with override_settings(LUMIN8_AUTH=conf.load({}, True)):
            code, _, err = run("--list")
        self.assertEqual(code, 2)
        self.assertIn("LUMIN8_ENTRA_TENANT_ID", err)

    def test_dry_run_unknown_actor(self):
        code, _, err = run("--list", "--actor", "ghost")
        self.assertEqual(code, 2)
