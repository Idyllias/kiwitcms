"""Diagnostic: one OK/FAIL line per sign-in check (contracts/management-commands.md)."""

import os

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand

from lumin8_auth import conf, graph, probe, services
from lumin8_auth.conf import current


class Command(BaseCommand):
    help = "Check that sign-in is configured and working. Exit 0 only if every check is OK."

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.failures = 0
        self.client = None

    def report(self, number, text, ok=True, reason="", note=""):
        if not ok:
            self.failures += 1
        result = "OK" + (f" ({note})" if note else "") if ok else f"FAIL {reason}"
        self.stdout.write(f"{number}. {text}: {result}")

    def check_config(self):
        try:
            conf.load(os.environ, settings.DEBUG)
            self.report(1, "configuration")
        except ImproperlyConfigured as err:
            self.report(1, "configuration", False, str(err))

    def check_probe(self, config):
        if config.mode == "dev":
            self.report(2, "probe", note="dev")
        else:
            self.report(2, "probe", probe.is_platform_auth_on(), probe.last_status())

    def check_token(self):
        try:
            self.client = graph.get_client()
            if hasattr(self.client, "token"):
                self.client.token()
            self.report(3, "graph token")
        except Exception as err:  # pylint: disable=broad-exception-caught
            self.report(3, "graph token", False, type(err).__name__)

    def check_roles(self):
        if self.client is None:
            return self.report(4, "graph roles", False, "no client")
        try:
            missing = graph.REQUIRED_ROLES - self.client.token_roles()
        except Exception as err:  # pylint: disable=broad-exception-caught
            return self.report(4, "graph roles", False, type(err).__name__)
        return self.report(
            4, "graph roles", not missing, "missing " + ", ".join(sorted(missing))
        )

    def check_bootstrap(self, config):
        if not config.bootstrap_oid:
            return self.report(5, "bootstrap lookup", note="not set")
        if self.client is None:
            return self.report(5, "bootstrap lookup", False, "no client")
        try:
            self.client.get_user(config.bootstrap_oid)
        except Exception as err:  # pylint: disable=broad-exception-caught
            return self.report(5, "bootstrap lookup", False, type(err).__name__)
        return self.report(5, "bootstrap lookup")

    def check_administrator(self):
        self.report(
            6,
            "administrator",
            services.active_admins().exists(),
            "no active administrator",
        )

    def handle(self, *args, **options):
        config = current()
        self.check_config()
        self.check_probe(config)
        self.check_token()
        self.check_roles()
        self.check_bootstrap(config)
        self.check_administrator()
        if self.failures:
            raise SystemExit(1)
