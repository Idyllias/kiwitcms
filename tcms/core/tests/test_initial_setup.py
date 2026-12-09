# -*- coding: utf-8 -*-
#
# Copyright (c) 2026 Alexander Todorov <atodorov@otb.bg>
#
# Licensed under the GPL 2.0: https://www.gnu.org/licenses/old-licenses/gpl-2.0.html
#
from io import StringIO
from unittest import mock
from uuid import uuid4

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

COMMAND_MODULE = "tcms.core.management.commands.initial_setup"


class TestInitialSetupCommand(TestCase):
    def test_aborts_on_insecure_secret_key(self):
        with self.assertRaisesMessage(
            CommandError, "Your SECRET_KEY setting is unsecure"
        ):
            call_command("initial_setup", stdout=StringIO())

    @override_settings(SECRET_KEY=uuid4().hex)
    def test_warns_when_registration_is_enabled(self):
        out = StringIO()
        with (
            mock.patch(f"{COMMAND_MODULE}.call_command"),
            mock.patch("builtins.input", return_value="example.com"),
        ):
            call_command("initial_setup", stdout=out)
        output = out.getvalue()

        self.assertIn(
            "Self-registration is enabled to everyone! "
            "Make sure this is intentional",
            output,
        )

    @override_settings(
        SECRET_KEY=uuid4().hex,
        AUTO_APPROVE_NEW_USERS=True,
    )
    def test_warns_when_new_users_are_auto_approved(self):
        out = StringIO()
        with (
            mock.patch(f"{COMMAND_MODULE}.call_command"),
            mock.patch("builtins.input", return_value="example.com"),
        ):
            call_command("initial_setup", stdout=out)
        output = out.getvalue()

        self.assertIn(
            "New accounts will be approved automatically! "
            "Make sure this is intentional",
            output,
        )

    @override_settings(
        SECRET_KEY=uuid4().hex,
        REGISTRATION_ENABLED=False,
        AUTO_APPROVE_NEW_USERS=False,
    )
    def test_no_warnings_when_both_settings_are_disabled(self):
        out = StringIO()
        with (
            mock.patch(f"{COMMAND_MODULE}.call_command"),
            mock.patch("builtins.input", return_value="example.com"),
        ):
            call_command("initial_setup", stdout=out)
        output = out.getvalue()

        self.assertNotIn("Self-registration is enabled", output)
        self.assertNotIn("New accounts will be approved automatically", output)
        self.assertNotIn("Your SECRET_KEY setting is unsecure", output)
