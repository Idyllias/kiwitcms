"""
Root urlconf while Azure storage is active (``ROOT_URLCONF`` override).

Owns ``MEDIA_URL`` downloads and the attachment delete URL, then includes the
upstream ``tcms.urls`` unchanged. Future overlays must add their routes through
the ``kiwitcms.plugins`` entry point, not by replacing ``ROOT_URLCONF``.
"""

import re

from django.conf import settings
from django.urls import include, re_path

from lumin8_storage import views

MEDIA_PREFIX = re.escape(settings.MEDIA_URL.lstrip("/"))

urlpatterns = [
    re_path(
        rf"^{MEDIA_PREFIX}(?P<path>.+)$",
        views.ServeUpload.as_view(),
        name="lumin8-uploads",
    ),
    re_path(
        r"^attachments/delete/(?P<attachment_pk>\d+)/$",
        views.DeleteAttachmentStrict.as_view(),
    ),
    re_path(r"", include("tcms.urls")),
]

handler500 = "tcms.core.views.server_error"
