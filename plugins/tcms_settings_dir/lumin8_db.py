# Wires the lumin8_db overlay (plugins/lumin8_db) into Kiwi TCMS settings.
# Source copy: plugins/lumin8_kiwitcms.Dockerfile copies it into the stock
# tcms_settings_dir package, where tcms.utils.settings.import_local_settings()
# executes it inside product settings (after DATABASES is defined). Needs the
# plugins installed.
# Does nothing unless LUMIN8_DB_AUTH is managed_identity or default.
import os

from lumin8_db import conf

conf.apply(globals(), os.environ)
