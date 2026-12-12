"""
Menu items for Kiwi's plugin loader (``tcms/settings/common.py``), which appends them to
the last top-level menu, MORE.

Imported while settings load, so it reads the environment directly and never touches
``django.conf.settings``. Everyone sees the item; non-administrators get 403.
"""

import os

from django.utils.translation import gettext_lazy as _

if os.environ.get("LUMIN8_AUTH_MODE", "off").strip().lower() in ("entra", "dev"):
    MENU_ITEMS = [(_("Access"), "/lumin8_auth/access/")]
else:
    MENU_ITEMS = []
