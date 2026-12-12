# pylint: disable=wildcard-import, unused-wildcard-import
"""
Test settings: upstream test settings with ``entra`` mode active.

Tests replace Graph with ``tests.fakes.FakeGraphClient`` and patch the probe.
"""

import os

from lumin8_auth import conf
from tcms.settings.test import *  # noqa: F401,F403

TEST_ENVIRON = {
    **os.environ,
    "LUMIN8_AUTH_MODE": "entra",
    "LUMIN8_ENTRA_TENANT_ID": "11111111-1111-1111-1111-111111111111",
    "LUMIN8_AUTH_PUBLIC_URL": "https://kiwi.test",
    "LUMIN8_GRAPH_CLIENT": "lumin8_auth.tests.fakes.FakeGraphClient",
}
for _key in (
    "LUMIN8_PRODUCTION_BUILD",
    "LUMIN8_BOOTSTRAP_ADMIN_OID",
    "LUMIN8_AUTH_API_PATHS",
    "LUMIN8_AUTH_TRUSTED_PROXY_HOPS",
):
    TEST_ENVIRON.pop(_key, None)

conf.apply(globals(), TEST_ENVIRON)

# plain storage: upstream's "raise on missing static file" one needs `npm install`
STORAGES = {
    **STORAGES,  # noqa: F405
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
