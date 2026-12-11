import os
import tempfile

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase
from parameterized import parameterized

from lumin8_storage import conf

KEY = "c2VjcmV0LWtleS12YWx1ZS1kby1ub3QtbG9n"  # base64 of a fake key
CONNECTION_STRING = (
    "DefaultEndpointsProtocol=https;AccountName=kiwiprod;"
    f"AccountKey={KEY};EndpointSuffix=core.windows.net"
)
VALID = {
    "KIWI_FILE_STORAGE": "azure",
    "KIWI_AZURE_STORAGE_ACCOUNT_NAME": "kiwiprod",
    "KIWI_AZURE_STORAGE_ACCOUNT_KEY": KEY,
    "KIWI_AZURE_STORAGE_CONTAINER": "kiwi-uploads",
}


def environ(**overrides):
    result = dict(VALID)
    for key, value in overrides.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = value
    return result


def base_scope():
    return {
        "INSTALLED_APPS": ["tcms.core"],
        "MIDDLEWARE": ["django.middleware.common.CommonMiddleware"],
        "STORAGES": {
            "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
            "staticfiles": {
                "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
            },
        },
        "ROOT_URLCONF": "tcms.urls",
    }


class ApplyTestCase(SimpleTestCase):
    def test_no_variables_changes_nothing(self):
        for env in (
            {},
            {"KIWI_FILE_STORAGE": "local"},
            {"KIWI_AZURE_STORAGE_PREFIX": ""},
        ):
            scope = base_scope()
            conf.apply(scope, env)
            self.assertEqual(scope, base_scope())

    def test_variables_with_local_storage_only_load_app(self):
        scope = base_scope()
        conf.apply(scope, environ(KIWI_FILE_STORAGE="local"))

        self.assertIn("lumin8_storage", scope["INSTALLED_APPS"])
        self.assertFalse(scope["LUMIN8_AZURE_STORAGE"].active)
        self.assertEqual(scope["STORAGES"], base_scope()["STORAGES"])
        self.assertEqual(scope["MIDDLEWARE"], base_scope()["MIDDLEWARE"])
        self.assertEqual(scope["ROOT_URLCONF"], "tcms.urls")

    def test_azure_rewires_storage_urls_and_middleware(self):
        scope = base_scope()
        original_apps = scope["INSTALLED_APPS"]
        original_storages = scope["STORAGES"]
        conf.apply(scope, environ())

        self.assertTrue(scope["LUMIN8_AZURE_STORAGE"].active)
        self.assertEqual(
            scope["STORAGES"]["default"],
            {"BACKEND": "lumin8_storage.storage.AzureBlobStorage"},
        )
        self.assertEqual(
            scope["MIDDLEWARE"][-1],
            "lumin8_storage.middleware.StorageUnavailableMiddleware",
        )
        self.assertEqual(scope["ROOT_URLCONF"], "lumin8_storage.urls")
        self.assertEqual(scope["INSTALLED_APPS"][-1], "lumin8_storage")
        # upstream objects are copied, never mutated in place
        self.assertEqual(original_apps, ["tcms.core"])
        self.assertEqual(
            original_storages["default"]["BACKEND"],
            "django.core.files.storage.FileSystemStorage",
        )

    @parameterized.expand(
        [
            ("no-vars", {}),
            ("local", {"KIWI_FILE_STORAGE": "local"}),
            ("azure", None),
        ]
    )
    def test_staticfiles_never_changes(self, _name, env):
        scope = base_scope()
        conf.apply(scope, environ() if env is None else env)
        self.assertEqual(
            scope["STORAGES"]["staticfiles"], base_scope()["STORAGES"]["staticfiles"]
        )

    def test_apply_is_idempotent(self):
        scope = base_scope()
        conf.apply(scope, environ())
        conf.apply(scope, environ())
        self.assertEqual(scope["INSTALLED_APPS"].count("lumin8_storage"), 1)
        self.assertEqual(
            scope["MIDDLEWARE"].count(
                "lumin8_storage.middleware.StorageUnavailableMiddleware"
            ),
            1,
        )


class LoadTestCase(SimpleTestCase):
    def test_account_key_defaults(self):
        config = conf.load(environ())
        self.assertEqual(config.auth, "account_key")
        self.assertEqual(config.account_name, "kiwiprod")
        self.assertEqual(config.account_key, KEY)
        self.assertEqual(config.prefix, "")
        self.assertIsNone(config.endpoint)
        self.assertEqual(config.connect_timeout, 5)
        self.assertEqual(config.read_timeout, 20)
        self.assertTrue(config.startup_probe)

    def test_connection_string(self):
        config = conf.load(
            environ(
                KIWI_AZURE_STORAGE_ACCOUNT_NAME=None,
                KIWI_AZURE_STORAGE_ACCOUNT_KEY=None,
                KIWI_AZURE_STORAGE_CONNECTION_STRING=CONNECTION_STRING,
            )
        )
        self.assertEqual(config.account_name, "kiwiprod")
        self.assertEqual(config.connection_string, CONNECTION_STRING)

    def test_managed_identity(self):
        client_id = "11111111-2222-3333-4444-555555555555"
        config = conf.load(
            environ(
                KIWI_AZURE_STORAGE_AUTH="managed_identity",
                KIWI_AZURE_STORAGE_ACCOUNT_KEY=None,
                KIWI_AZURE_STORAGE_MANAGED_IDENTITY_CLIENT_ID=client_id,
                KIWI_AZURE_STORAGE_AUDIENCE="https://storage.azure.us",
            )
        )
        self.assertEqual(config.auth, "managed_identity")
        self.assertIsNone(config.account_key)
        self.assertEqual(config.managed_identity_client_id, client_id)
        self.assertEqual(config.audience, "https://storage.azure.us")

    def test_system_assigned_identity_needs_no_client_id(self):
        config = conf.load(
            environ(
                KIWI_AZURE_STORAGE_AUTH="managed_identity",
                KIWI_AZURE_STORAGE_ACCOUNT_KEY=None,
            )
        )
        self.assertIsNone(config.managed_identity_client_id)

    def test_secret_from_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".key", delete=False) as handle:
            handle.write(KEY + "\n")
        self.addCleanup(os.unlink, handle.name)

        config = conf.load(environ(KIWI_AZURE_STORAGE_ACCOUNT_KEY=handle.name))
        self.assertEqual(config.account_key, KEY)

    @parameterized.expand(
        [
            ("folder", "folder/"),
            ("folder/", "folder/"),
            ("a/b", "a/b/"),
            ("", ""),
        ]
    )
    def test_prefix_normalised(self, value, expected):
        config = conf.load(environ(KIWI_AZURE_STORAGE_PREFIX=value))
        self.assertEqual(config.prefix, expected)

    @parameterized.expand(
        [
            (
                "https://kiwi.blob.core.usgovcloudapi.net/",
                "https://kiwi.blob.core.usgovcloudapi.net",
            ),
            (
                "http://127.0.0.1:10000/devstoreaccount1",
                "http://127.0.0.1:10000/devstoreaccount1",
            ),
            (
                "http://localhost:10000/devstoreaccount1",
                "http://localhost:10000/devstoreaccount1",
            ),
        ]
    )
    def test_endpoint_accepted(self, value, expected):
        config = conf.load(environ(KIWI_AZURE_STORAGE_ENDPOINT=value))
        self.assertEqual(config.endpoint, expected)

    def test_http_endpoint_allowed_with_flag(self):
        config = conf.load(
            environ(
                KIWI_AZURE_STORAGE_ENDPOINT="http://azurite:10000/devstoreaccount1",
                KIWI_AZURE_STORAGE_ALLOW_HTTP="true",
            )
        )
        self.assertEqual(config.endpoint, "http://azurite:10000/devstoreaccount1")

    @parameterized.expand(
        [
            (
                "azurite-loopback",
                "DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;"
                f"AccountKey={KEY};BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1",
                {},
            ),
            (
                "http-with-flag",
                f"DefaultEndpointsProtocol=http;AccountName=kiwiprod;AccountKey={KEY}",
                {"KIWI_AZURE_STORAGE_ALLOW_HTTP": "true"},
            ),
            (
                "https-blob-endpoint",
                f"AccountName=kiwiprod;AccountKey={KEY};"
                "BlobEndpoint=https://kiwiprod.privatelink.blob.core.windows.net",
                {},
            ),
            ("no-protocol", f"AccountName=kiwiprod;AccountKey={KEY}", {}),
        ]
    )
    def test_connection_string_endpoints_accepted(self, _name, value, extra):
        config = conf.load(
            environ(
                KIWI_AZURE_STORAGE_ACCOUNT_NAME=None,
                KIWI_AZURE_STORAGE_ACCOUNT_KEY=None,
                KIWI_AZURE_STORAGE_CONNECTION_STRING=value,
                **extra,
            )
        )
        self.assertEqual(config.connection_string, value)

    def test_local_mode_names_the_stray_variable(self):
        env = {"KIWI_AZURE_STORAGE_STARTUP_PROBE": "false"}

        with self.assertRaises(ImproperlyConfigured) as context:
            conf.load(env)

        message = str(context.exception)
        self.assertTrue(message.startswith("KIWI_AZURE_STORAGE_CONTAINER"), message)
        self.assertNotIn("KIWI_FILE_STORAGE=azure", message)
        self.assertIn("KIWI_FILE_STORAGE=local", message)
        self.assertIn("found: KIWI_AZURE_STORAGE_STARTUP_PROBE", message)

    def test_repr_masks_secrets(self):
        for env in (
            environ(),
            environ(
                KIWI_AZURE_STORAGE_ACCOUNT_KEY=None,
                KIWI_AZURE_STORAGE_CONNECTION_STRING=CONNECTION_STRING,
            ),
        ):
            config = conf.load(env)
            self.assertNotIn(KEY, repr(config))
            self.assertNotIn(KEY, str(config))
            self.assertIn("***", repr(config))


class InvalidConfigurationTestCase(SimpleTestCase):
    @parameterized.expand(
        [
            ("storage-mode", {"KIWI_FILE_STORAGE": "s3"}, "KIWI_FILE_STORAGE"),
            ("azure-without-vars", "ONLY_MODE", "KIWI_AZURE_STORAGE_CONTAINER"),
            (
                "no-container",
                {"KIWI_AZURE_STORAGE_CONTAINER": None},
                "KIWI_AZURE_STORAGE_CONTAINER",
            ),
            (
                "bad-container",
                {"KIWI_AZURE_STORAGE_CONTAINER": "Bad_Name"},
                "KIWI_AZURE_STORAGE_CONTAINER",
            ),
            (
                "double-hyphen",
                {"KIWI_AZURE_STORAGE_CONTAINER": "a--b"},
                "KIWI_AZURE_STORAGE_CONTAINER",
            ),
            (
                "no-account",
                {"KIWI_AZURE_STORAGE_ACCOUNT_NAME": None},
                "KIWI_AZURE_STORAGE_ACCOUNT_NAME",
            ),
            (
                "bad-account",
                {"KIWI_AZURE_STORAGE_ACCOUNT_NAME": "Kiwi-Prod"},
                "KIWI_AZURE_STORAGE_ACCOUNT_NAME",
            ),
            (
                "no-key",
                {"KIWI_AZURE_STORAGE_ACCOUNT_KEY": None},
                "KIWI_AZURE_STORAGE_ACCOUNT_KEY",
            ),
            (
                "bad-key",
                {"KIWI_AZURE_STORAGE_ACCOUNT_KEY": "not base64 !!"},
                "KIWI_AZURE_STORAGE_ACCOUNT_KEY",
            ),
            ("bad-auth", {"KIWI_AZURE_STORAGE_AUTH": "sas"}, "KIWI_AZURE_STORAGE_AUTH"),
            (
                "conn-string-incomplete",
                {
                    "KIWI_AZURE_STORAGE_CONNECTION_STRING": "AccountName=kiwiprod;Secret=abc"
                },
                "KIWI_AZURE_STORAGE_CONNECTION_STRING",
            ),
            (
                "conn-string-with-identity",
                {
                    "KIWI_AZURE_STORAGE_AUTH": "managed_identity",
                    "KIWI_AZURE_STORAGE_CONNECTION_STRING": CONNECTION_STRING,
                },
                "KIWI_AZURE_STORAGE_CONNECTION_STRING",
            ),
            (
                "conn-string-http-protocol",
                {
                    "KIWI_AZURE_STORAGE_CONNECTION_STRING": (
                        "DefaultEndpointsProtocol=http;AccountName=kiwiprod;"
                        f"AccountKey={KEY}"
                    )
                },
                "KIWI_AZURE_STORAGE_CONNECTION_STRING",
            ),
            (
                "conn-string-bad-protocol",
                {
                    "KIWI_AZURE_STORAGE_CONNECTION_STRING": (
                        f"DefaultEndpointsProtocol=ftp;AccountName=kiwiprod;AccountKey={KEY}"
                    )
                },
                "KIWI_AZURE_STORAGE_CONNECTION_STRING",
            ),
            (
                "conn-string-http-blob-endpoint",
                {
                    "KIWI_AZURE_STORAGE_CONNECTION_STRING": (
                        f"DefaultEndpointsProtocol=https;AccountName=kiwiprod;AccountKey={KEY};"
                        "BlobEndpoint=http://kiwiprod.blob.example.com"
                    )
                },
                "KIWI_AZURE_STORAGE_CONNECTION_STRING",
            ),
            (
                # the SDK reads keys case-insensitively, so must the check
                "conn-string-lowercase-blob-endpoint",
                {
                    "KIWI_AZURE_STORAGE_CONNECTION_STRING": (
                        f"accountname=kiwiprod;accountkey={KEY};"
                        "blobendpoint=http://kiwiprod.blob.example.com"
                    )
                },
                "KIWI_AZURE_STORAGE_CONNECTION_STRING",
            ),
            (
                "conn-string-http-secondary",
                {
                    "KIWI_AZURE_STORAGE_CONNECTION_STRING": (
                        f"AccountName=kiwiprod;AccountKey={KEY};"
                        "BlobEndpoint=https://kiwiprod.blob.example.com;"
                        "BlobSecondaryEndpoint=http://kiwiprod-secondary.blob.example.com"
                    )
                },
                "KIWI_AZURE_STORAGE_CONNECTION_STRING",
            ),
            (
                "endpoint-with-conn-string",
                {
                    "KIWI_AZURE_STORAGE_CONNECTION_STRING": CONNECTION_STRING,
                    "KIWI_AZURE_STORAGE_ENDPOINT": "https://kiwiprod.example.com",
                },
                "KIWI_AZURE_STORAGE_ENDPOINT",
            ),
            (
                "bad-client-id",
                {
                    "KIWI_AZURE_STORAGE_AUTH": "managed_identity",
                    "KIWI_AZURE_STORAGE_MANAGED_IDENTITY_CLIENT_ID": "not-a-guid",
                },
                "KIWI_AZURE_STORAGE_MANAGED_IDENTITY_CLIENT_ID",
            ),
            (
                "abs-prefix",
                {"KIWI_AZURE_STORAGE_PREFIX": "/abs"},
                "KIWI_AZURE_STORAGE_PREFIX",
            ),
            (
                "dotdot-prefix",
                {"KIWI_AZURE_STORAGE_PREFIX": "a/../b"},
                "KIWI_AZURE_STORAGE_PREFIX",
            ),
            (
                "http-endpoint",
                {"KIWI_AZURE_STORAGE_ENDPOINT": "http://kiwi.example.com"},
                "KIWI_AZURE_STORAGE_ENDPOINT",
            ),
            (
                "not-url",
                {"KIWI_AZURE_STORAGE_ENDPOINT": "kiwi.example.com"},
                "KIWI_AZURE_STORAGE_ENDPOINT",
            ),
            (
                "bad-bool",
                {"KIWI_AZURE_STORAGE_ALLOW_HTTP": "maybe"},
                "KIWI_AZURE_STORAGE_ALLOW_HTTP",
            ),
            (
                "zero-timeout",
                {"KIWI_AZURE_STORAGE_CONNECT_TIMEOUT": "0"},
                "KIWI_AZURE_STORAGE_CONNECT_TIMEOUT",
            ),
            (
                "text-timeout",
                {"KIWI_AZURE_STORAGE_READ_TIMEOUT": "soon"},
                "KIWI_AZURE_STORAGE_READ_TIMEOUT",
            ),
            (
                "bad-probe",
                {"KIWI_AZURE_STORAGE_STARTUP_PROBE": "2"},
                "KIWI_AZURE_STORAGE_STARTUP_PROBE",
            ),
        ]
    )
    def test_refuses_and_names_variable(self, _name, overrides, variable):
        if overrides == "ONLY_MODE":
            env = {"KIWI_FILE_STORAGE": "azure"}
        else:
            env = environ(**overrides)

        with self.assertRaises(ImproperlyConfigured) as context:
            conf.apply(base_scope(), env)

        message = str(context.exception)
        self.assertTrue(message.startswith(variable), message)
        for key, value in env.items():
            if key.startswith("KIWI_AZURE_STORAGE_") and len(value) > 3:
                self.assertNotIn(value, message)
        self.assertNotIn(KEY, message)
