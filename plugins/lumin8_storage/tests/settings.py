# pylint: disable=wildcard-import, unused-wildcard-import
"""
Test settings: upstream test settings with Azure storage active.

Unit tests replace the Azure client with ``tests.fakes.FakeContainerClient``.
``test_azurite`` talks to a real Azurite emulator when LUMIN8_AZURITE_URL is set.
"""

import os

from lumin8_storage import conf
from tcms.settings.test import *  # noqa: F401,F403

AZURITE_URL = os.environ.get(
    "LUMIN8_AZURITE_URL", "http://127.0.0.1:10000/devstoreaccount1"
)

# well-known public Azurite development key, not a secret
AZURITE_KEY = (
    "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsu"
    "Fq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="
)

TEST_ENVIRON = {
    **os.environ,
    "KIWI_FILE_STORAGE": "azure",
    "KIWI_AZURE_STORAGE_ACCOUNT_NAME": "devstoreaccount1",
    "KIWI_AZURE_STORAGE_ACCOUNT_KEY": AZURITE_KEY,
    "KIWI_AZURE_STORAGE_CONTAINER": "kiwi-test",
    "KIWI_AZURE_STORAGE_ENDPOINT": AZURITE_URL,
    "KIWI_AZURE_STORAGE_ALLOW_HTTP": "true",
    "KIWI_AZURE_STORAGE_STARTUP_PROBE": "false",
}

conf.apply(globals(), TEST_ENVIRON)

# The overlay ships no static files. Upstream's "raise on missing static file"
# test storage needs `npm install` in tcms/ for every page that renders, including
# 404 pages, so overlay tests use the plain storage.
STORAGES = {
    **STORAGES,  # noqa: F405
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
