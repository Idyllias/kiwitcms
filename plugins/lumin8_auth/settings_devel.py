# pylint: disable=wildcard-import, unused-wildcard-import
"""
Local development settings: upstream devel settings plus the storage overlay (when
installed) and the auth overlay, both configured from environment variables.

    LUMIN8_AUTH_MODE=dev LUMIN8_DEV_USER_EMAIL=dev@example.test \
        ./manage.py runserver --settings=lumin8_auth.settings_devel
"""

import importlib.util
import os

from lumin8_auth import conf
from tcms.settings.devel import *  # noqa: F401,F403

if importlib.util.find_spec("lumin8_storage") is not None:
    from lumin8_storage import conf as storage_conf

    storage_conf.apply(globals(), os.environ)

conf.apply(globals(), os.environ)
