# pylint: disable=wildcard-import, unused-wildcard-import
"""
Local development settings: upstream devel settings plus the Azure overlay,
configured from KIWI_AZURE_STORAGE_* environment variables.
"""

import os

from lumin8_storage import conf
from tcms.settings.devel import *  # noqa: F401,F403

conf.apply(globals(), os.environ)
