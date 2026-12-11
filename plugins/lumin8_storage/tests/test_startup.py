import dataclasses

from azure.core.exceptions import ClientAuthenticationError, ServiceRequestError
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db.models.signals import pre_delete
from django.test import TestCase, override_settings
from parameterized import parameterized

from lumin8_storage import conf, signals
from lumin8_storage.apps import startup_probe
from lumin8_storage.tests.fakes import FakeAzureMixin
from tcms.signals import handle_attachments_pre_delete


def probing_config(**changes):
    return dataclasses.replace(
        settings.LUMIN8_AZURE_STORAGE, startup_probe=True, **changes
    )


class FailFastConfigurationTestCase(TestCase):
    def test_missing_container_refuses_to_start(self):
        scope = {
            "INSTALLED_APPS": [],
            "MIDDLEWARE": [],
            "STORAGES": {"default": {}, "staticfiles": {}},
        }
        with self.assertRaises(ImproperlyConfigured) as context:
            conf.apply(
                scope,
                {
                    "KIWI_FILE_STORAGE": "azure",
                    "KIWI_AZURE_STORAGE_ACCOUNT_NAME": "kiwiprod",
                    "KIWI_AZURE_STORAGE_ACCOUNT_KEY": "a2V5",
                },
            )
        self.assertTrue(
            str(context.exception).startswith("KIWI_AZURE_STORAGE_CONTAINER")
        )


class StartupProbeTestCase(FakeAzureMixin, TestCase):
    @parameterized.expand(
        [
            ("unreachable", ServiceRequestError("no route to host")),
            ("bad-credentials", ClientAuthenticationError("bad signature")),
        ]
    )
    def test_outage_logs_error_and_continues(self, _name, error):
        self.container.fail_with(error)

        with self.assertLogs("lumin8_storage", "ERROR") as logs:
            startup_probe(probing_config())

        self.assertIn("unreachable at startup", "\n".join(logs.output))
        self.assertNotIn(
            settings.LUMIN8_AZURE_STORAGE.account_key, "\n".join(logs.output)
        )

    def test_private_container_starts(self):
        startup_probe(probing_config())
        self.assertEqual(self.container.calls, [("container", None)])

    def test_public_container_refuses_to_start(self):
        self.container.set_public(True)

        with self.assertRaises(ImproperlyConfigured) as context:
            startup_probe(probing_config())

        message = str(context.exception)
        self.assertTrue(message.startswith("KIWI_AZURE_STORAGE_CONTAINER kiwi-test"))
        self.assertIn("public access", message)

    def test_ready_probes_when_enabled(self):
        self.container.set_public(True)
        app = apps.get_app_config("lumin8_storage")

        with override_settings(LUMIN8_AZURE_STORAGE=probing_config()):
            with self.assertRaises(ImproperlyConfigured):
                app.ready()

    def test_ready_skips_probe_when_disabled(self):
        self.container.set_public(True)
        app = apps.get_app_config("lumin8_storage")

        app.ready()  # test settings: KIWI_AZURE_STORAGE_STARTUP_PROBE=false

        self.assertNotIn(("container", None), self.container.calls)

    def test_ready_does_nothing_when_local(self):
        app = apps.get_app_config("lumin8_storage")

        with override_settings(LUMIN8_AZURE_STORAGE=probing_config(active=False)):
            app.ready()

        self.build_client.assert_not_called()


class SignalSwapTestCase(TestCase):
    def test_upstream_receiver_found_for_every_sender(self):
        senders = signals.attachment_senders()
        self.assertEqual(
            {sender.__name__ for sender in senders},
            {"TestPlan", "TestCase", "TestRun", "TestExecution", "Bug"},
        )
        # put the upstream receivers back as stock Kiwi TCMS connects them
        for sender in senders:
            pre_delete.connect(handle_attachments_pre_delete, sender=sender)

        result = signals.install_tolerant_receivers()

        # if upstream renames or stops connecting the receiver this fails
        self.assertEqual(result, {sender.__name__: True for sender in senders})
        for sender in senders:
            # upstream receiver is gone, the tolerant wrapper is connected
            self.assertFalse(
                pre_delete.disconnect(handle_attachments_pre_delete, sender=sender)
            )
            uid = f"lumin8-tolerant-{sender.__name__}"
            self.assertTrue(pre_delete.disconnect(sender=sender, dispatch_uid=uid))
            pre_delete.connect(
                signals.tolerant_attachments_pre_delete, sender=sender, dispatch_uid=uid
            )
