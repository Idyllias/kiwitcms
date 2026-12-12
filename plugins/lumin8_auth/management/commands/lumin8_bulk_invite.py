"""Invite existing accounts to sign in with Microsoft 365 (FR-016a)."""

from django.core.management.base import BaseCommand

from lumin8_auth import services
from lumin8_auth.conf import current


class Command(BaseCommand):
    help = (
        "Invite existing accounts to sign in with Microsoft 365 (works in every mode)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--list", action="store_true", help="show accounts and exit"
        )
        parser.add_argument("--exclude", nargs="*", default=[], metavar="USERNAME")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument(
            "--yes", action="store_true", help="do not ask for confirmation"
        )
        parser.add_argument("--actor", help="username recorded as the inviter")

    def fail(self, message):
        self.stderr.write(message)
        raise SystemExit(2)

    def require_configuration(self):
        config = current()
        if not config.tenant_id:
            self.fail("LUMIN8_ENTRA_TENANT_ID is required")
        if not config.public_url:
            self.fail("LUMIN8_AUTH_PUBLIC_URL is required")

    def find_actor(self, username):
        if not username:
            return None
        actor = services.User.objects.filter(username=username).first()
        if actor is None:
            self.fail(f"unknown --actor {username}")
        return actor

    def show(self, eligible, not_invitable):
        self.stdout.write("username\temail\tgroups")
        for user in eligible:
            names = sorted(group.name for group in user.groups.all())
            self.stdout.write(f"{user.username}\t{user.email}\t{','.join(names)}")
        for user, reason in not_invitable:
            self.stdout.write(f"not invitable: {user.username}\t{reason}")

    def report(self, result, eligible):
        self.stdout.write(
            f"sent={len(result['sent'])} skipped={len(result['skipped'])} "
            f"failed={len(result['failed'])}"
        )
        names = {user.pk: user.username for user in eligible}
        for kind in ("skipped", "failed"):
            for item in result[kind]:
                self.stdout.write(
                    f"{kind}: {names.get(item['id'], item['id'])} {item['reason']}"
                )

    def handle(self, *args, **options):
        self.require_configuration()
        actor = self.find_actor(options["actor"])

        eligible, not_invitable = services.bulk_candidates()
        excluded = set(options["exclude"])
        eligible = list(filter(lambda user: user.username not in excluded, eligible))
        self.show(eligible, not_invitable)
        if options["list"]:
            return

        if eligible and not (options["yes"] or options["dry_run"]):
            answer = input(f"Send {len(eligible)} invitations? [y/N] ")
            if answer.strip().lower() not in ("y", "yes"):
                self.stdout.write("aborted")
                return

        ids = []
        for user in eligible:
            ids.append(user.pk)
        try:
            result = services.bulk_invite(
                ids, actor or "cli", dry_run=options["dry_run"]
            )
        except Exception as err:  # pylint: disable=broad-exception-caught
            self.fail(f"Graph is not usable: {type(err).__name__}")
        self.report(result, eligible)
        if result["failed"]:
            raise SystemExit(1)
