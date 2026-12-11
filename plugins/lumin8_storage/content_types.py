"""
Content type policy for downloads (FR-009).

Only raster images that browsers cannot execute are served with their own type
so they display inline. Everything else, including SVG and HTML, is served as
plain text so it can never run in the Kiwi TCMS origin.
"""

import posixpath

INLINE_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

INERT_TYPE = "text/plain; charset=utf-8"


def serving_type(name):
    extension = posixpath.splitext(name)[1].lower()
    return INLINE_IMAGE_TYPES.get(extension, INERT_TYPE)
