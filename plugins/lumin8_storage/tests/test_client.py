from unittest import mock

from azure.core.exceptions import (
    ClientAuthenticationError,
    HttpResponseError,
    ResourceExistsError,
    ResourceNotFoundError,
    ServiceRequestError,
    ServiceResponseError,
)
from django.test import SimpleTestCase
from parameterized import parameterized

from lumin8_storage import conf, storage
from lumin8_storage.exceptions import UNAVAILABLE_MESSAGE, StorageUnavailable

KEY = "c2VjcmV0LWtleS12YWx1ZS1kby1ub3QtbG9n"
CONNECTION_STRING = (
    "DefaultEndpointsProtocol=https;AccountName=kiwiprod;"
    f"AccountKey={KEY};EndpointSuffix=core.windows.net"
)


def make_config(**overrides):
    env = {
        "KIWI_FILE_STORAGE": "azure",
        "KIWI_AZURE_STORAGE_ACCOUNT_NAME": "kiwiprod",
        "KIWI_AZURE_STORAGE_ACCOUNT_KEY": KEY,
        "KIWI_AZURE_STORAGE_CONTAINER": "kiwi-uploads",
    }
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return conf.load(env)


def http_error(status):
    err = HttpResponseError(message=f"server said {KEY}")
    err.status_code = status
    return err


class TranslateErrorsTestCase(SimpleTestCase):
    @parameterized.expand(
        [
            ("connect", ServiceRequestError(f"cannot connect {KEY}")),
            ("response", ServiceResponseError("connection reset")),
            ("auth", ClientAuthenticationError(f"bad signature {CONNECTION_STRING}")),
            ("server-500", http_error(500)),
            ("server-503", http_error(503)),
            # managed identity without the Blob Data role, or storage firewall
            ("unauthorized-401", http_error(401)),
            ("forbidden-403", http_error(403)),
        ]
    )
    def test_maps_to_storage_unavailable(self, _name, error):
        config = make_config()
        with self.assertLogs("lumin8_storage", "ERROR") as logs:
            with self.assertRaises(StorageUnavailable) as context:
                with storage.translate_errors("upload", "attachments/a.txt", config):
                    raise error

        self.assertIs(context.exception.__cause__, error)
        self.assertEqual(str(context.exception), UNAVAILABLE_MESSAGE)
        self.assertEqual(len(logs.output), 1)
        output = logs.output[0]
        self.assertIn("upload", output)
        self.assertIn("attachments/a.txt", output)
        self.assertIn("kiwiprod", output)
        self.assertIn("kiwi-uploads", output)
        self.assertNotIn(KEY, output)
        self.assertNotIn("AccountKey", output)

    def test_not_found_is_kept(self):
        with self.assertRaises(ResourceNotFoundError):
            with storage.translate_errors("exists", "x", make_config()):
                raise ResourceNotFoundError("missing")

    def test_client_errors_are_kept(self):
        with self.assertRaises(ResourceExistsError):
            with storage.translate_errors("upload", "x", make_config()):
                raise ResourceExistsError("exists")

    @parameterized.expand([("bad-request", 400), ("conflict", 409), ("range", 416)])
    def test_other_4xx_are_kept(self, _name, status):
        error = http_error(status)
        with self.assertRaises(HttpResponseError) as context:
            with storage.translate_errors("upload", "x", make_config()):
                raise error
        self.assertIs(context.exception, error)


@mock.patch.object(storage, "WorkloadIdentityCredential")
@mock.patch.object(storage, "ManagedIdentityCredential")
@mock.patch.object(storage, "BlobServiceClient")
class BuildContainerClientTestCase(SimpleTestCase):
    def assert_common_options(self, kwargs):
        policy = kwargs["retry_policy"]
        # waits about 1 s, then 3 s: not the SDK default of 15 s, then 18 s
        self.assertEqual(policy.total_retries, 2)
        self.assertEqual(policy.initial_backoff, 1)
        self.assertEqual(policy.increment_base, 2)
        self.assertEqual(policy.random_jitter_range, 1)
        self.assertEqual(kwargs["connection_timeout"], 5)
        self.assertEqual(kwargs["read_timeout"], 20)
        self.assertEqual(kwargs["max_chunk_get_size"], 512 * 1024)
        self.assertEqual(kwargs["max_single_get_size"], 512 * 1024)
        self.assertEqual(kwargs["max_single_put_size"], 4 * 1024 * 1024)

    def test_account_key(self, service_cls, managed_cls, workload_cls):
        client = storage.build_container_client(make_config())

        args, kwargs = service_cls.call_args
        self.assertEqual(args, ("https://kiwiprod.blob.core.windows.net",))
        self.assertEqual(
            kwargs["credential"], {"account_name": "kiwiprod", "account_key": KEY}
        )
        self.assertNotIn("audience", kwargs)
        self.assert_common_options(kwargs)
        service_cls.return_value.get_container_client.assert_called_once_with(
            "kiwi-uploads"
        )
        self.assertIs(
            client, service_cls.return_value.get_container_client.return_value
        )
        managed_cls.assert_not_called()
        workload_cls.assert_not_called()

    def test_custom_endpoint(self, service_cls, _managed_cls, _workload_cls):
        storage.build_container_client(
            make_config(
                KIWI_AZURE_STORAGE_ENDPOINT="https://kiwiprod.privatelink.blob.core.windows.net/",
                KIWI_AZURE_STORAGE_CONNECT_TIMEOUT="3",
                KIWI_AZURE_STORAGE_READ_TIMEOUT="9",
            )
        )
        args, kwargs = service_cls.call_args
        self.assertEqual(args, ("https://kiwiprod.privatelink.blob.core.windows.net",))
        self.assertEqual(kwargs["connection_timeout"], 3)
        self.assertEqual(kwargs["read_timeout"], 9)

    def test_connection_string(self, service_cls, managed_cls, _workload_cls):
        storage.build_container_client(
            make_config(
                KIWI_AZURE_STORAGE_ACCOUNT_NAME=None,
                KIWI_AZURE_STORAGE_ACCOUNT_KEY=None,
                KIWI_AZURE_STORAGE_CONNECTION_STRING=CONNECTION_STRING,
            )
        )
        args, kwargs = service_cls.from_connection_string.call_args
        self.assertEqual(args, (CONNECTION_STRING,))
        self.assert_common_options(kwargs)
        service_cls.assert_not_called()
        managed_cls.assert_not_called()

    def test_system_assigned_identity(self, service_cls, managed_cls, workload_cls):
        with mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop("AZURE_FEDERATED_TOKEN_FILE", None)
            storage.build_container_client(
                make_config(
                    KIWI_AZURE_STORAGE_AUTH="managed_identity",
                    KIWI_AZURE_STORAGE_ACCOUNT_KEY=None,
                )
            )
        managed_cls.assert_called_once_with()
        workload_cls.assert_not_called()
        self.assertIs(
            service_cls.call_args.kwargs["credential"], managed_cls.return_value
        )

    def test_user_assigned_identity_and_audience(
        self, service_cls, managed_cls, _workload_cls
    ):
        client_id = "11111111-2222-3333-4444-555555555555"
        with mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop("AZURE_FEDERATED_TOKEN_FILE", None)
            storage.build_container_client(
                make_config(
                    KIWI_AZURE_STORAGE_AUTH="managed_identity",
                    KIWI_AZURE_STORAGE_ACCOUNT_KEY=None,
                    KIWI_AZURE_STORAGE_MANAGED_IDENTITY_CLIENT_ID=client_id,
                    KIWI_AZURE_STORAGE_AUDIENCE="https://storage.azure.us",
                )
            )
        managed_cls.assert_called_once_with(client_id=client_id)
        self.assertEqual(
            service_cls.call_args.kwargs["audience"], "https://storage.azure.us"
        )

    def test_workload_identity(self, service_cls, managed_cls, workload_cls):
        with mock.patch.dict(
            "os.environ", {"AZURE_FEDERATED_TOKEN_FILE": "/var/run/token"}
        ):
            storage.build_container_client(
                make_config(
                    KIWI_AZURE_STORAGE_AUTH="managed_identity",
                    KIWI_AZURE_STORAGE_ACCOUNT_KEY=None,
                )
            )
        workload_cls.assert_called_once_with()
        managed_cls.assert_not_called()
        self.assertIs(
            service_cls.call_args.kwargs["credential"], workload_cls.return_value
        )
