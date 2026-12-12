"""Create, rotate, disable, enable, delete and list service accounts."""

from datetime import datetime

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand

from lumin8_auth import services
from lumin8_auth.models import ServiceAccount


class Command(BaseCommand):
    help = "Manage service accounts (API-only password logins)."

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)
        create = sub.add_parser("create")
        create.add_argument("name")
        create.add_argument("--group", action="append", default=[])
        create.add_argument("--expires", default=None, help="YYYY-MM-DD or never")
        create.add_argument("--description", default="")
        rotate = sub.add_parser("rotate")
        rotate.add_argument("name")
        rotate.add_argument("--expires", default=None, help="YYYY-MM-DD or never")
        for name in ("disable", "enable", "delete"):
            sub.add_parser(name).add_argument("name")
        sub.add_parser("list")

    def fail(self, message):
        self.stderr.write(message)
        raise SystemExit(2)

    def expiry(self, value):
        if value is None:
            return services.DEFAULT
        if value == "never":
            return None
        try:
            day = datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            self.fail("--expires must be YYYY-MM-DD or never")
        return services.end_of_day(day)

    def account(self, name):
        found = (
            ServiceAccount.objects.select_related("user")
            .filter(user__username=name)
            .first()
        )
        if found is None:
            self.fail(f"no service account named {name}")
        return found

    def handle(self, *args, **options):
        action = options["action"]
        try:
            if action == "create":
                groups = list(Group.objects.filter(name__in=options["group"]))
                missing = set(options["group"]) - {g.name for g in groups}
                if missing:
                    self.fail(f"unknown group: {', '.join(sorted(missing))}")
                _, password = services.create_service_account(
                    options["name"],
                    groups,
                    self.expiry(options["expires"]),
                    options["description"],
                    actor=None,
                )
                self.stdout.write(password)
            elif action == "rotate":
                password = services.rotate_service_account(
                    self.account(options["name"]), self.expiry(options["expires"])
                )
                self.stdout.write(password)
            elif action in ("disable", "enable"):
                services.set_service_account_active(
                    self.account(options["name"]), action == "enable"
                )
            elif action == "delete":
                services.delete_service_account(self.account(options["name"]))
            else:
                for account in ServiceAccount.objects.select_related("user"):
                    state = "active" if account.user.is_active else "disabled"
                    expires = account.password_expires_at or "never"
                    self.stdout.write(f"{account.user.username}\t{state}\t{expires}")
        except ValidationError as err:
            self.fail("; ".join(err.messages))
