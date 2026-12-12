# Wires the lumin8_auth overlay (plugins/lumin8_auth) into Kiwi TCMS settings.
# Source copy: plugins/lumin8_kiwitcms.Dockerfile copies it into the stock
# tcms_settings_dir package, where tcms.utils.settings.import_local_settings()
# executes it inside product settings. Needs the plugins installed.
# Does nothing unless LUMIN8_AUTH_MODE is entra or dev.
import os

from lumin8_auth import conf

conf.apply(globals(), os.environ)
