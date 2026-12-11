# Wires the lumin8_storage overlay (plugins/lumin8_storage) into Kiwi TCMS settings.
# Source copy: plugins/lumin8_kiwitcms.Dockerfile copies it into the stock
# tcms_settings_dir package, where tcms.utils.settings.import_local_settings()
# executes it inside product settings. Needs the plugins installed.
# Does nothing unless KIWI_AZURE_STORAGE_* variables are set.
import os

from lumin8_storage import conf

conf.apply(globals(), os.environ)
