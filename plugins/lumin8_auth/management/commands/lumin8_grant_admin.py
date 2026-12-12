"""Recovery: link a directory identity to an account and make it a superuser."""

import uuid

from django.core.management.base import BaseCommand, CommandError

from lumin8_auth import services
from lumin8_auth.conf import current
from lumin8_auth.principal import Principal


class Command(BaseCommand):
    help = "Link a directory identity to an account and make it a superuser (recovery)."

    def add_arguments(self, parser):
        parser.add_argument("--oid", required=True, help="Entra object id (GUID)")
        parser.add_argument("--username", help="Existing Kiwi username to link")

    def fail(self, message):
        self.stderr.write(message)
        raise SystemExit(2)

    def handle(self, *args, **options):
        try:
            oid = str(uuid.UUID(options["oid"])).lower()
        except ValueError:
            self.fail("--oid must be a GUID")
        tenant = current().tenant_id
        if not tenant:
            self.fail("LUMIN8_ENTRA_TENANT_ID is required")
        username = options.get("username")
        principal = Principal(tenant_id=tenant, object_id=oid, name="", email="")
        try:
            user = services.bootstrap_admin(principal, username=username, actor="cli")
        except Exception as err:  # pylint: disable=broad-exception-caught
            raise CommandError(str(err)) from err
        self.stdout.write(f"linked {user.username}")
