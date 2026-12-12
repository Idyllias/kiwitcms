"""Who is an administrator, who is a service account (FR-018, FR-025b)."""

from functools import wraps

from django.core.exceptions import PermissionDenied
from django.http import Http404

from lumin8_auth.conf import current

ADMIN_GROUP = "Administrator"


def is_service_account(user):
    if not getattr(user, "pk", None):
        return False
    cached = getattr(user, "_lumin8_is_sa", None)
    if cached is None:
        cached = hasattr(user, "serviceaccount")
        user._lumin8_is_sa = cached  # pylint: disable=protected-access
    return cached


def has_admin_rights(user):
    """Superuser or in the Administrator group, ignoring the other checks."""
    if user.is_superuser:
        return True
    return user.groups.filter(name=ADMIN_GROUP).exists()


def is_administrator(user):
    return (
        bool(getattr(user, "is_authenticated", False))
        and user.is_active
        and not is_service_account(user)
        and has_admin_rights(user)
    )


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):  # pylint: disable=nested-function-found
        if not current().active:
            raise Http404()
        if not is_administrator(request.user):
            raise PermissionDenied()
        return view(request, *args, **kwargs)

    return wrapper
