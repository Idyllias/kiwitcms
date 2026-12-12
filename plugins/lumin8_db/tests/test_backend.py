from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from lumin8_db.postgresql import base

BASE = {
    "ENGINE": "lumin8_db.postgresql",
    "NAME": "kiwi",
    "USER": "office-tools-prd-litmus",
    "PASSWORD": "",
    "HOST": "pg.example.test",
    "PORT": "5432",
    "OPTIONS": {"sslmode": "require"},
    "LUMIN8_ENTRA": {"mode": "managed_identity", "client_id": "cid"},
    "TIME_ZONE": None,
    "CONN_MAX_AGE": 0,
    "CONN_HEALTH_CHECKS": False,
    "AUTOCOMMIT": True,
    "ATOMIC_REQUESTS": False,
    "TEST": {},
}


def wrapper(**changes):
    return base.DatabaseWrapper({**BASE, **changes})


class BackendTest(SimpleTestCase):
    def test_connection_uses_the_token_as_password(self):
        provider = mock.Mock()
        provider.get.return_value = "entra-token"
        with mock.patch.object(
            base.token, "provider_for", return_value=provider
        ) as for_:
            params = wrapper().get_connection_params()
        for_.assert_called_once_with("managed_identity", "cid")
        self.assertEqual("entra-token", params["password"])
        self.assertEqual("office-tools-prd-litmus", params["user"])
        self.assertEqual("pg.example.test", params["host"])
        self.assertEqual("require", params["sslmode"])
        self.assertEqual("kiwi", params["dbname"])

    def test_each_connection_asks_the_provider_again(self):
        provider = mock.Mock()
        provider.get.side_effect = ["one", "two"]
        db = wrapper()
        with mock.patch.object(base.token, "provider_for", return_value=provider):
            self.assertEqual("one", db.get_connection_params()["password"])
            self.assertEqual("two", db.get_connection_params()["password"])

    def test_without_entra_settings_it_refuses_to_start(self):
        settings = {k: v for k, v in BASE.items() if k != "LUMIN8_ENTRA"}
        with self.assertRaisesRegex(ImproperlyConfigured, "LUMIN8_DB_AUTH"):
            base.DatabaseWrapper(settings)

    def test_pool_is_refused(self):
        with self.assertRaisesRegex(ImproperlyConfigured, "pool"):
            wrapper(OPTIONS={"pool": True})
