# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import dataclasses

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from lumin8_auth import conf, graph, services
from lumin8_auth.models import AccessRecord, Invitation
from lumin8_auth.tests.fakes import AuthTestMixin, FakeGraphClient, principal_headers

User = get_user_model()
PAGES = [
    "/lumin8_auth/access/",
    "/lumin8_auth/access/invite/",
    "/lumin8_auth/access/bulk-invite/",
    "/lumin8_auth/access/service-accounts/new/",
]


class AccessPageTests(AuthTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = self.make_admin()
        self.h = self.admin_headers(self.admin)

    def test_who_can_open(self):
        tester = self.make_user("t", groups=[self.tester])
        th = principal_headers(self.make_link(tester))
        group_admin = self.make_user("ga", groups=[self.admin_group])
        gh = principal_headers(self.make_link(group_admin))
        for page in PAGES:
            self.assertEqual(self.client.get(page, **th).status_code, 403, page)
            self.assertEqual(self.client.get(page, **gh).status_code, 200, page)
            self.assertEqual(self.client.get(page, **self.h).status_code, 200, page)

    def test_hidden_when_mode_off(self):
        off = conf.load({}, True)
        with override_settings(LUMIN8_AUTH=off):
            self.assertEqual(self.client.get("/lumin8_auth/access/").status_code, 404)

    def test_people_tab_lists_unlinked_and_removed(self):
        self.make_user("legacy")
        self.make_user("gone", is_active=False)
        r = self.client.get("/lumin8_auth/access/", **self.h)
        self.assertContains(r, "legacy")
        self.assertContains(r, "Not linked")
        self.assertContains(r, "Removed")

    def test_empty_states(self):
        r = self.client.get("/lumin8_auth/access/", **self.h)
        self.assertContains(r, "No pending invitations")
        self.assertContains(r, "No service accounts")

    def test_remove_restore_updates_record_and_notifications(self):
        user = self.make_user("m", groups=[self.tester])
        self.make_link(user)
        from tcms.tests.factories import TestRunFactory

        run = TestRunFactory(manager=user, default_tester=user)
        run.cc.add(user)
        self.assertIn(user.email, run.get_notify_addrs())
        self.client.post(
            f"/lumin8_auth/access/people/{user.pk}/", {"action": "remove"}, **self.h
        )
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertEqual(
            AccessRecord.objects.get(user=user).access_changed_by, self.admin
        )
        self.assertNotIn(user.email, run.get_notify_addrs())
        self.client.post(
            f"/lumin8_auth/access/people/{user.pk}/", {"action": "restore"}, **self.h
        )
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertIn(user.email, run.get_notify_addrs())

    def test_group_change_applies_next_request(self):
        user = self.make_user("m", groups=[self.tester])
        oid = self.make_link(user)
        headers = principal_headers(oid)
        self.assertEqual(
            self.client.get("/lumin8_auth/access/", **headers).status_code, 403
        )
        admin_client = Client()
        admin_client.post(
            f"/lumin8_auth/access/people/{user.pk}/",
            {"action": "save", "groups": [self.admin_group.pk]},
            **self.h,
        )
        self.assertEqual(
            self.client.get("/lumin8_auth/access/", **headers).status_code, 200
        )

    def test_password_only_admin_does_not_count_as_last_admin(self):
        # a superuser with no directory link cannot sign in, so it is no safety net
        legacy = self.make_user("legacy-root", is_superuser=True)
        self.assertNotIn(
            legacy.pk, services.active_admins().values_list("pk", flat=True)
        )
        r = self.client.post(
            f"/lumin8_auth/access/people/{self.admin.pk}/",
            {"action": "remove"},
            **self.h,
        )
        self.assertContains(r, "At least one active administrator must remain")
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_last_admin_guard(self):
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            r = self.client.post(
                f"/lumin8_auth/access/people/{self.admin.pk}/",
                {"action": "remove"},
                **self.h,
            )
        self.assertContains(r, "At least one active administrator must remain")
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        self.assertTrue(any("last_admin_protected" in line for line in logs.output))
        # group-only sole admin cannot demote self either
        self.admin.is_superuser = False
        self.admin.save()
        self.admin.groups.add(self.admin_group)
        r = self.client.post(
            f"/lumin8_auth/access/people/{self.admin.pk}/",
            {"action": "save", "groups": [self.tester.pk]},
            **self.h,
        )
        self.assertContains(r, "At least one active administrator must remain")
        # with a second admin it is allowed
        self.make_admin("o")
        self.client.post(
            f"/lumin8_auth/access/people/{self.admin.pk}/",
            {"action": "remove"},
            **self.h,
        )
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.is_active)

    def test_directory_search(self):
        FakeGraphClient.add_person("ali@x.test", "Ali Baba")
        linked = FakeGraphClient.add_person("alice@x.test", "Alice")
        self.make_link(self.make_user("alice"), linked.id)
        self.assertEqual(
            self.client.get(
                "/lumin8_auth/access/directory-search/?q=al", **self.h
            ).status_code,
            400,
        )
        data = self.client.get(
            "/lumin8_auth/access/directory-search/?q=ali", **self.h
        ).json()
        self.assertTrue(data["available"])
        states = {r["email"]: r["state"] for r in data["results"]}
        self.assertEqual(states, {"ali@x.test": "none", "alice@x.test": "linked"})
        FakeGraphClient.fail_with(graph.DirectoryUnavailable("x"))
        data = self.client.get(
            "/lumin8_auth/access/directory-search/?q=ali", **self.h
        ).json()
        self.assertEqual(data, {"results": [], "available": False})

    def test_invite_without_public_url_names_the_setting(self):
        missing = dataclasses.replace(conf.current(), public_url=None)
        legacy = self.make_user("legacy", groups=[self.tester])
        with override_settings(LUMIN8_AUTH=missing):
            r = self.client.post(
                "/lumin8_auth/access/invite/",
                {"email": "new@x.test", "groups": [self.tester.pk]},
                **self.h,
            )
            self.assertContains(r, "LUMIN8_AUTH_PUBLIC_URL is required")
            r = self.client.post(
                "/lumin8_auth/access/bulk-invite/batch/",
                {"user_ids": [legacy.pk]},
                content_type="application/json",
                **self.h,
            )
            self.assertEqual(r.status_code, 400)
        self.assertFalse(Invitation.objects.exists())

    def test_invite_form_flow(self):
        FakeGraphClient.add_person("new@x.test")
        r = self.client.post(
            "/lumin8_auth/access/invite/",
            {"email": "new@x.test", "groups": [self.tester.pk]},
            **self.h,
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Invitation.objects.get().kind, "member")
        FakeGraphClient.fail_with(graph.DirectoryRejected("domain blocked"))
        r = self.client.post(
            "/lumin8_auth/access/invite/",
            {"email": "o@y.test", "groups": [self.tester.pk]},
            **self.h,
        )
        self.assertContains(r, "domain blocked")
        FakeGraphClient.fail_with(graph.DirectoryUnavailable("x"))
        r = self.client.post(
            "/lumin8_auth/access/invite/",
            {"email": "o@y.test", "groups": [self.tester.pk]},
            **self.h,
        )
        self.assertContains(r, "Try again in a minute")
        self.assertEqual(Invitation.objects.count(), 1)

    def test_invite_form_defaults_to_default_groups(self):
        r = self.client.get("/lumin8_auth/access/invite/", **self.h)
        self.assertEqual(r.context["form"].fields["groups"].initial, [self.tester.pk])

    def test_csrf_enforced(self):
        strict = Client(enforce_csrf_checks=True)
        r = strict.post("/lumin8_auth/access/invite/", {"email": "a@x.test"}, **self.h)
        self.assertEqual(r.status_code, 403)
