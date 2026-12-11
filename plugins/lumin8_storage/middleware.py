from django.contrib import messages
from django.http import HttpResponseRedirect, JsonResponse

from lumin8_storage.exceptions import StorageUnavailable
from lumin8_storage.views import safe_next, unavailable_response


class StorageUnavailableMiddleware:
    """
    Turns ``StorageUnavailable`` raised by a view into a friendly response
    (FR-014). RPC calls never get here: django-modern-rpc returns the message
    as an RPC error because ``StorageUnavailable`` is an ``RPCException``.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):  # pylint: disable=no-self-use
        if not isinstance(exception, StorageUnavailable):
            return None

        message = str(exception)
        if request.headers.get("X-Return-Form-Errors"):
            return JsonResponse({"attachment_file": [message]}, status=400)

        # django-attachments views (add/delete): back to the page with a message
        if "attachments" in getattr(request.resolver_match, "namespaces", ()):
            messages.error(request, message)
            next_url = request.POST.get("next") or request.GET.get("next")
            return HttpResponseRedirect(safe_next(next_url, request))

        return unavailable_response(message)
