# pylint: disable=objects-update-used,avoid-list-comprehension,no-self-use,import-outside-toplevel
# pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments,invalid-name
# pylint: disable=protected-access,nested-class-found,unused-variable
import unittest

from django.test import LiveServerTestCase

from lumin8_auth.tests.fakes import AuthTestMixin

try:
    import tcms_api
except ImportError:  # pragma: no cover
    tcms_api = None


@unittest.skipIf(tcms_api is None, "tcms-api is not installed")
class TcmsApiContractTests(AuthTestMixin, LiveServerTestCase):
    """FR-025c / SC-009: the stock client logs in with a service account, no changes."""

    def test_client_logs_in_and_reads(self):
        from django.contrib.auth.models import Permission

        _, password = self.make_service_account("ci")
        self.tester.permissions.add(*Permission.objects.filter(codename="view_testrun"))
        from tcms_api import TCMS  # pylint: disable=import-outside-toplevel

        rpc = TCMS(
            url=f"{self.live_server_url}/xml-rpc/", username="ci", password=password
        ).exec
        self.assertEqual(rpc.TestRun.filter({}), [])
