from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from lumin8_db import conf


def settings_dict(**database):
    default = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "kiwi",
        "USER": "office-tools-prd-litmus",
        "PASSWORD": "",
        "HOST": "pg.example.test",
        "PORT": "5432",
        "OPTIONS": {},
    }
    return {"DATABASES": {"default": {**default, **database}}}


class ConfTest(SimpleTestCase):
    def test_off_by_default_changes_nothing(self):
        settings = settings_dict(ENGINE="django.db.backends.mysql", USER="kiwi")
        before = repr(settings)
        conf.apply(settings, {})
        conf.apply(settings, {"LUMIN8_DB_AUTH": "password"})
        self.assertEqual(before, repr(settings))

    def test_managed_identity_switches_engine_and_drops_password(self):
        settings = settings_dict(PASSWORD="left-over")
        conf.apply(settings, {"LUMIN8_DB_AUTH": "managed_identity"})
        database = settings["DATABASES"]["default"]
        self.assertEqual("lumin8_db.postgresql", database["ENGINE"])
        self.assertEqual("", database["PASSWORD"])
        self.assertEqual("require", database["OPTIONS"]["sslmode"])
        self.assertEqual(
            {"mode": "managed_identity", "client_id": None}, database["LUMIN8_ENTRA"]
        )

    def test_client_id_is_passed_on(self):
        settings = settings_dict()
        conf.apply(
            settings,
            {
                "LUMIN8_DB_AUTH": "managed_identity",
                "LUMIN8_DB_MANAGED_IDENTITY_CLIENT_ID": "abc",
            },
        )
        self.assertEqual(
            "abc", settings["DATABASES"]["default"]["LUMIN8_ENTRA"]["client_id"]
        )

    def test_explicit_sslmode_is_kept(self):
        settings = settings_dict(OPTIONS={"sslmode": "verify-full"})
        conf.apply(settings, {"LUMIN8_DB_AUTH": "default"})
        self.assertEqual(
            "verify-full", settings["DATABASES"]["default"]["OPTIONS"]["sslmode"]
        )

    def test_unknown_mode_is_refused(self):
        with self.assertRaisesRegex(ImproperlyConfigured, "LUMIN8_DB_AUTH"):
            conf.apply(settings_dict(), {"LUMIN8_DB_AUTH": "entra"})

    def test_needs_postgresql(self):
        settings = settings_dict(ENGINE="django.db.backends.mysql")
        with self.assertRaisesRegex(ImproperlyConfigured, "postgresql"):
            conf.apply(settings, {"LUMIN8_DB_AUTH": "managed_identity"})

    def test_stock_user_is_refused(self):
        with self.assertRaisesRegex(ImproperlyConfigured, "KIWI_DB_USER"):
            conf.apply(
                settings_dict(USER="kiwi"), {"LUMIN8_DB_AUTH": "managed_identity"}
            )
