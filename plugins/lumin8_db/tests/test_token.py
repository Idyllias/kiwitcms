# pylint: disable=too-few-public-methods
import os
from types import SimpleNamespace
from unittest import mock

from django.db import OperationalError
from django.test import SimpleTestCase

from lumin8_db import token


class FakeCredential:
    def __init__(self, lifetimes):
        self.lifetimes = list(lifetimes)
        self.calls = 0
        self.scopes = []

    def get_token(self, scope):
        self.calls += 1
        self.scopes.append(scope)
        return SimpleNamespace(
            token=f"tok{self.calls}", expires_on=1000.0 + self.lifetimes.pop(0)
        )


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Factory:
    """Hands out one credential and counts how often it was asked."""

    def __init__(self, credential=None, fail_first=False):
        self.credential = credential or FakeCredential([3600])
        self.fail_first = fail_first
        self.created = 0

    def __call__(self):
        self.created += 1
        if self.fail_first and self.created == 1:
            raise RuntimeError("no identity endpoint")
        return self.credential


def make(lifetimes=(3600, 3600)):
    credential = FakeCredential(lifetimes)
    clock = Clock()
    factory = Factory(credential)
    return token.TokenProvider(factory, clock), credential, clock, factory


class TokenProviderTest(SimpleTestCase):
    def test_asks_for_the_postgres_scope(self):
        provider, credential, _, _ = make()
        provider.get()
        self.assertEqual(
            ["https://ossrdbms-aad.database.windows.net/.default"], credential.scopes
        )

    def test_token_is_cached(self):
        provider, credential, clock, factory = make()
        self.assertEqual("tok1", provider.get())
        clock.now += 1000
        self.assertEqual("tok1", provider.get())
        self.assertEqual(1, credential.calls)
        self.assertEqual(1, factory.created)

    def test_token_is_renewed_before_it_expires(self):
        provider, credential, clock, _ = make()
        provider.get()
        clock.now += 3600 - token.REFRESH_MARGIN + 1
        self.assertEqual("tok2", provider.get())
        self.assertEqual(2, credential.calls)

    def test_failure_is_an_operational_error(self):
        provider = token.TokenProvider(Factory(fail_first=True), Clock())
        with self.assertRaisesRegex(OperationalError, "no identity endpoint"):
            provider.get()

    def test_failure_is_retried_next_time(self):
        provider = token.TokenProvider(Factory(fail_first=True), Clock())
        with self.assertRaises(OperationalError):
            provider.get()
        self.assertEqual("tok1", provider.get())

    def test_provider_for_is_shared_per_setting(self):
        same = token.provider_for("managed_identity", "x")
        self.assertIs(same, token.provider_for("managed_identity", "x"))
        self.assertIsNot(same, token.provider_for("managed_identity", "y"))


class MakeCredentialTest(SimpleTestCase):
    """The option name differs between the credential chain and single credentials."""

    def _build(self, mode, client_id, federated=False):
        built = {}

        def recorder(name):
            def build(**kwargs):
                built[name] = kwargs
                return name

            return build

        env = {"AZURE_FEDERATED_TOKEN_FILE": "/tmp/token"} if federated else {}
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.multiple(
            "azure.identity",
            DefaultAzureCredential=recorder("default"),
            ManagedIdentityCredential=recorder("managed"),
            WorkloadIdentityCredential=recorder("workload"),
        ):
            if not federated:
                os.environ.pop("AZURE_FEDERATED_TOKEN_FILE", None)
            return token.make_credential(mode, client_id), built

    def test_default_chain_uses_managed_identity_client_id(self):
        cred, built = self._build("default", "abc")
        self.assertEqual(cred, "default")
        self.assertEqual(built["default"], {"managed_identity_client_id": "abc"})

    def test_default_chain_without_client_id_passes_nothing(self):
        _, built = self._build("default", None)
        self.assertEqual(built["default"], {})

    def test_managed_identity_uses_client_id(self):
        cred, built = self._build("managed_identity", "abc")
        self.assertEqual(cred, "managed")
        self.assertEqual(built["managed"], {"client_id": "abc"})

    def test_workload_identity_uses_client_id(self):
        cred, built = self._build("managed_identity", "abc", federated=True)
        self.assertEqual(cred, "workload")
        self.assertEqual(built["workload"], {"client_id": "abc"})
