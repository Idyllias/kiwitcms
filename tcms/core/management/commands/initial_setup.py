# -*- coding: utf-8 -*-
# Copyright (c) 2020 Ivajlo Karabojkov <karabojkov@kitbg.com>
# Copyright (c) 2020-2026 Alexander Todorov <atodorov@otb.bg>
#
# Licensed under the GPL 2.0 or later: https://www.gnu.org/licenses/old-licenses/gpl-2.0.html
#
import os

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _


class Command(BaseCommand):
    help = "Performs initial setup of *NEW* Kiwi TCMS installation."

    def add_arguments(self, parser):
        parser.add_argument(
            "--database",
            default=DEFAULT_DB_ALIAS,
            choices=tuple(connections),
            help='Specifies the database to use. Default is "default".',
        )

    def handle(self, *args, **kwargs):
        verbosity = kwargs["verbosity"]
        database = kwargs["database"]

        try:
            validate_password(settings.SECRET_KEY)
        except ValidationError:
            raise CommandError(
                format_html(
                    _(
                        "Your SECRET_KEY setting is unsecure. "
                        'See <a href="{doc_url}">documentation</a> and change it immediately'
                    ),
                    doc_url="https://kiwitcms.readthedocs.io/en/latest/installing_docker.html#customization",
                )
            ) from None

        if settings.REGISTRATION_ENABLED:
            self.stdout.write(
                self.style.WARNING(
                    _(
                        "Self-registration is enabled to everyone! "
                        "Make sure this is intentional"
                    )
                )
            )

        if settings.AUTO_APPROVE_NEW_USERS:
            self.stdout.write(
                self.style.WARNING(
                    _(
                        "New accounts will be approved automatically! "
                        "Make sure this is intentional"
                    )
                )
            )

        self.stdout.write("\n1. Applying migrations:")
        call_command("migrate", verbosity=verbosity, database=database)

        self.stdout.write("\n2. Creating superuser:")
        call_command("createsuperuser", verbosity=verbosity, database=database)

        self.stdout.write("\n3. Setting the domain name:")
        domain = os.environ.get("KIWI_TENANTS_DOMAIN")
        if not domain:
            domain = input("Enter Kiwi TCMS domain: ")  # nosec
        call_command(
            "set_domain", verbosity=verbosity, database=database, domain=domain
        )

        if "tcms_tenants" in settings.INSTALLED_APPS:
            self.stdout.write("\n4. Creating public & empty tenants:")
            call_command(
                "initialize_tenants",
                verbosity=verbosity,
                domain=domain,
            )

        self.stdout.write("\n5. Setting permissions:")
        call_command("refresh_permissions", verbosity=verbosity)

        self.stdout.write("\nInitial setup finished.")
