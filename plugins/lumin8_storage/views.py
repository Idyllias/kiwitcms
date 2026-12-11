import posixpath
from urllib.parse import quote

from attachments import views as attachment_views
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.files.storage import default_storage
from django.db import transaction
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseNotModified,
    HttpResponseRedirect,
    StreamingHttpResponse,
)
from django.utils.decorators import method_decorator
from django.utils.http import http_date, parse_etags, url_has_allowed_host_and_scheme
from django.views import View

from lumin8_storage import delete_mode
from lumin8_storage.content_types import serving_type
from lumin8_storage.exceptions import StorageUnavailable

RETRY_AFTER_SECONDS = 30


def safe_name(path):
    """
    Return ``path`` as a storage name or raise Http404 for anything that could
    escape the uploads prefix. Azure treats ``\\`` like ``/`` so it is refused too.
    """
    unsafe = (
        not path,
        path.startswith(("/", "..")),
        "\x00" in path or "\\" in path,
        posixpath.normpath(path) != path,
    )
    if any(unsafe):
        raise Http404("Invalid path")
    return path


def unavailable_response(message):
    response = HttpResponse(
        message, status=503, content_type="text/plain; charset=utf-8"
    )
    response["Retry-After"] = str(RETRY_AFTER_SECONDS)
    return response


def safe_next(url, current_request):
    if url and url_has_allowed_host_and_scheme(
        url,
        allowed_hosts={current_request.get_host()},
        require_https=current_request.is_secure(),
    ):
        return url
    return "/"


@method_decorator(
    permission_required("attachments.view_attachment", raise_exception=True),
    name="dispatch",
)
class ServeUpload(View):
    """
    Streams an uploaded file from Azure Blob Storage to a permitted user.
    Replaces upstream ``ViewAttachment`` + nginx ``X-Accel-Redirect`` while
    Azure storage is active.
    """

    http_method_names = ["get"]

    def get(self, request, path):  # pylint: disable=no-self-use
        name = safe_name(path)
        try:
            if_none_match = request.headers.get("If-None-Match")
            if if_none_match:
                properties = default_storage.properties(name)
                etags = parse_etags(if_none_match)
                if "*" in etags or properties.etag in etags:
                    response = HttpResponseNotModified()
                    response["ETag"] = properties.etag
                    return response

            properties, chunks = default_storage.open_stream(name)
        except FileNotFoundError as err:
            raise Http404("File not found") from err
        except StorageUnavailable as err:
            return unavailable_response(str(err))

        basename = posixpath.basename(name)
        response = StreamingHttpResponse(chunks, content_type=serving_type(name))
        response["Content-Length"] = str(properties.size)
        response["Content-Disposition"] = (
            f"inline; filename*=UTF-8''{quote(basename, safe='')}"
        )
        response["ETag"] = properties.etag
        response["Last-Modified"] = http_date(properties.last_modified.timestamp())
        response["Cache-Control"] = "private, no-cache"
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return response


# Permission rules (delete own attachment / delete foreign attachments) are
# enforced by the upstream view this wraps, exactly as before.
@method_decorator(login_required, name="dispatch")
class DeleteAttachmentStrict(View):  # pylint: disable=missing-permission-required
    """
    Runs upstream ``attachments.views.delete_attachment`` inside a transaction in
    strict delete mode: when Azure is unavailable nothing is deleted and the user
    sees an error instead of a success message (FR-012a).
    """

    http_method_names = ["get"]

    def get(self, request, attachment_pk):  # pylint: disable=no-self-use
        failed = False
        # messages already pending (loaded or queued) before upstream runs
        pending_before = len(messages.get_messages(request))
        try:
            with delete_mode.strict_tracking() as failures, transaction.atomic():
                response = attachment_views.delete_attachment(request, attachment_pk)
                if failures:
                    transaction.set_rollback(True)
                    failed = True
        except StorageUnavailable:
            failed = True

        if not failed:
            return response

        # drop the "Your attachment was deleted." message queued upstream, but
        # keep messages that were pending before. Iterating marks every message
        # used, so the earlier ones are queued again.
        pending = list(messages.get_messages(request))
        for message in pending[:pending_before]:
            messages.add_message(
                request, message.level, message.message, extra_tags=message.extra_tags
            )
        messages.error(request, str(StorageUnavailable()))
        return HttpResponseRedirect(safe_next(request.GET.get("next"), request))
