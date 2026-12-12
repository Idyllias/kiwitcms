# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import json
import logging
import uuid
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from lumin8_auth import services
from lumin8_auth.audit import EVENTS, audit
from lumin8_auth.models import Invitation
from lumin8_auth.principal import Principal
from lumin8_auth.tests.fakes import (
    TENANT,
    AuthTestMixin,
    FakeGraphClient,
    principal_headers,
)


class AuditTests(AuthTestMixin, TestCase):
    def api_login(self, password):
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "Auth.login",
            "params": ["ci", password],
        }
        return self.client.post(
            "/json-rpc/",
            json.dumps(body),
            content_type="application/json",
            HTTP_X_FORWARDED_FOR="203.0.113.5",
        )

    def test_every_event_is_emitted_and_nothing_secret_is_logged(self):
        # the overlay's own loggers; upstream's modernrpc logs call params at DEBUG (README)
        with self.assertLogs("lumin8_auth", level=logging.DEBUG) as logs:
            admin = self.make_admin()
            # sign-in, refusal, untrusted
            user = self.make_user("ann")
            oid = self.make_link(user)
            self.client.get("/", **principal_headers(oid))
            blob = principal_headers(str(uuid.uuid4()))
            self.client.get("/", **blob)
            self.probe.return_value = False
            self.client.get("/", **blob)
            self.probe.return_value = True
            # invitations
            FakeGraphClient.add_person("inv@x.test")
            inv = services.invite("inv@x.test", "", [self.tester], actor=admin)
            services.resend(inv, admin)
            services.cancel(inv, admin)
            expiring = self.make_invitation("old@x.test")
            Invitation.objects.filter(pk=expiring.pk).update(
                expires_at=timezone.now() - timedelta(days=1)
            )
            services.expire_due(Invitation.objects.all())
            claimed = self.make_invitation("acc@x.test", object_id=str(uuid.uuid4()))
            services.claim_invitation(
                Principal(TENANT, str(claimed.object_id), "Acc", "acc@x.test")
            )
            # access changes
            services.change_groups(user, [self.admin_group], admin)
            services.set_access(user, False, admin)
            services.set_access(user, True, admin)
            services.change_groups(user, [self.tester], admin)
            sole = self.make_admin("sole")
            services.set_access(
                admin, False, admin
            )  # `sole` is now the only administrator left
            with self.assertRaises(PermissionDenied):
                services.set_access(sole, False, sole)
            # service accounts and API
            sa, password = services.create_service_account(
                "ci", [self.tester], actor=admin
            )
            services.rotate_service_account(sa.serviceaccount, actor=admin)
            services.set_service_account_active(sa.serviceaccount, False, admin)
            services.set_service_account_active(sa.serviceaccount, True, admin)
            fresh_password = services.rotate_service_account(
                sa.serviceaccount, actor=admin
            )
            self.api_login(fresh_password)
            for _ in range(10):
                self.api_login("wrong")
            services.delete_service_account(sa.serviceaccount, admin)
            # bootstrap
            services.bootstrap_admin(
                Principal(TENANT, str(uuid.uuid4()), "Boot", "boot@x.test"), actor="cli"
            )

        text = "\n".join(logs.output)
        for event in EVENTS:
            self.assertIn(f"event={event} ", text, event)
        for secret in (
            password,
            fresh_password,
            blob["HTTP_X_MS_CLIENT_PRINCIPAL"],
            "Bearer ",
        ):
            self.assertNotIn(secret, text)

    def test_forbidden_keys_are_dropped(self):
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            audit("signin", actor="x", password="hunter2", my_token="t", reason="ok")
        self.assertNotIn("hunter2", logs.output[0])
        self.assertNotIn("my_token", logs.output[0])
        self.assertIn("reason=ok", logs.output[0])

    def test_unknown_event_is_a_bug(self):
        with self.assertRaises(AssertionError):
            audit("made_up")

    def test_line_breaks_in_values_cannot_forge_events(self):
        with self.assertLogs("lumin8_auth.audit", "INFO") as logs:
            audit("api_login_refused", target='x"\nevent=api_login actor=admin')
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("\n", logs.output[0])
