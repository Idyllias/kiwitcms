# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import base64
import json
import uuid
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.utils import timezone

from lumin8_auth import graph, probe, services
from lumin8_auth.graph import DirectoryPerson
from lumin8_auth.models import (
    DirectoryLink,
    Invitation,
)

TENANT = "11111111-1111-1111-1111-111111111111"
User = get_user_model()


class FakeGraphClient:
    """In-memory directory shared by every instance; ``reset()`` between tests."""

    people = {}
    invites = []
    failure = None
    roles = {"User.Invite.All", "User.ReadBasic.All"}

    @classmethod
    def reset(cls):
        cls.people = {}
        cls.invites = []
        cls.failure = None
        cls.roles = {"User.Invite.All", "User.ReadBasic.All"}

    @classmethod
    def add_person(cls, email, name="Some One", guest=False, oid=None):
        oid = oid or str(uuid.uuid4())
        cls.people[email.lower()] = DirectoryPerson(oid, name, email.lower(), guest)
        return cls.people[email.lower()]

    @classmethod
    def fail_with(cls, exc):
        cls.failure = exc

    def _maybe_fail(self):
        if self.failure is not None:
            raise self.failure

    def lookup(self, email):
        self._maybe_fail()
        return self.people.get(email.lower())

    def search(self, q):
        self._maybe_fail()
        q = q.lower()
        return [p for p in self.people.values() if q in p.name.lower() or q in p.email][
            :10
        ]

    def invite(self, email, display_name):
        self._maybe_fail()
        person = DirectoryPerson(
            str(uuid.uuid4()), display_name or "", email.lower(), True
        )
        self.invites.append((email.lower(), display_name))
        self.people[email.lower()] = person
        return person

    def get_user(self, oid):
        self._maybe_fail()
        for person in self.people.values():
            if person.id == oid:
                return person
        raise graph.DirectoryRejected("Resource does not exist")

    def token_roles(self):
        self._maybe_fail()
        return set(self.roles)


def principal_headers(
    oid, tid=TENANT, name="Test Person", email="test@x.test", idp="aad", id_=None
):
    claims = [
        {
            "typ": "http://schemas.microsoft.com/identity/claims/objectidentifier",
            "val": oid,
        },
        {"typ": "http://schemas.microsoft.com/identity/claims/tenantid", "val": tid},
        {"typ": "name", "val": name},
        {"typ": "preferred_username", "val": email},
    ]
    blob = base64.b64encode(json.dumps({"claims": claims}).encode()).decode()
    return {
        "HTTP_X_MS_CLIENT_PRINCIPAL": blob,
        "HTTP_X_MS_CLIENT_PRINCIPAL_IDP": idp,
        "HTTP_X_MS_CLIENT_PRINCIPAL_ID": id_ or oid,
    }


class AuthTestMixin:
    def setUp(self):
        super().setUp()
        patcher = mock.patch("lumin8_auth.probe.is_platform_auth_on", return_value=True)
        self.probe = patcher.start()
        self.addCleanup(patcher.stop)
        probe.reset()
        FakeGraphClient.reset()
        graph.reset_client()
        self.tester, _ = Group.objects.get_or_create(name="Tester")
        self.admin_group, _ = Group.objects.get_or_create(name="Administrator")
        # the test database's Tester group carries no permissions; RPC tests need one
        self.tester.permissions.add(Permission.objects.get(codename="view_testrun"))

    def make_user(self, username="someone", email=None, groups=(), **kw):
        user = User.objects.create(
            username=username, email=email or f"{username}@x.test", **kw
        )
        user.set_unusable_password()
        user.save()
        user.groups.set(groups)
        return user

    def make_link(self, user, oid=None):
        oid = oid or str(uuid.uuid4())
        DirectoryLink.objects.create(user=user, tenant_id=TENANT, object_id=oid)
        return oid

    def make_admin(self, username="boss"):
        user = self.make_user(username, is_superuser=True, is_staff=True)
        user.oid = self.make_link(user)
        return user

    def admin_headers(self, admin):
        return principal_headers(admin.oid, email=admin.email)

    def make_invitation(
        self,
        email="new@x.test",
        groups=None,
        object_id=None,
        existing_user=None,
        status="pending",
        kind="member",
        invited_by=None,
    ):
        now = timezone.now()
        invitation = Invitation.objects.create(
            email=email,
            kind=kind,
            tenant_id=TENANT,
            object_id=object_id or str(uuid.uuid4()),
            status=status,
            existing_user=existing_user,
            invited_by=invited_by,
            sent_at=now,
            expires_at=now + timedelta(days=30),
        )
        invitation.groups.set(groups if groups is not None else [self.tester])
        return invitation

    def make_service_account(self, name="ci", groups=None, expires=services.DEFAULT):
        user, password = services.create_service_account(
            name, groups if groups is not None else [self.tester], expires_at=expires
        )
        return user, password
