"""
Authentication backends that replace ``ModelBackend`` in ``entra`` and ``dev`` modes
(research R7). Both subclass it, so ``get_user``, group permissions and the inactive-user
check behave exactly like stock.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.utils import timezone

from lumin8_auth import throttle
from lumin8_auth.audit import audit
from lumin8_auth.conf import current
from lumin8_auth.permissions import has_admin_rights


class EntraBackend(ModelBackend):
    """People sign in through the platform; this backend never checks a password."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        return None


def is_api_path(path):
    return path.startswith(current().api_paths)


class ServiceAccountBackend(ModelBackend):
    """Password login for service accounts, on API paths only (FR-025, 025b, 025d, 025e)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if request is None or not is_api_path(request.path):
            return None
        if username is None or password is None:
            return None

        address = throttle.client_address(request)
        if throttle.is_blocked(address):
            audit("api_login_refused", target=username, ip=address, reason="blocked")
            return None

        reason, user = self._check(username, password)
        if reason:
            throttle.record_failure(address, username)
            audit("api_login_refused", target=username, ip=address, reason=reason)
            return None

        account = user.serviceaccount
        account.last_used_at = timezone.now()
        account.save(update_fields=["last_used_at"])
        audit("api_login", actor=user, ip=address)
        return user

    @staticmethod
    def _check(username, password):
        user_model = get_user_model()
        user = (
            user_model.objects.select_related("serviceaccount")
            .filter(**{user_model.USERNAME_FIELD: username})
            .first()
        )

        if user is None or not hasattr(user, "serviceaccount"):
            reason = "not_service_account"
        elif not user.is_active:
            reason = "disabled"
        elif user.serviceaccount.expired:
            reason = "expired"
        elif has_admin_rights(user):
            reason = "admin_rights"
        elif not user.check_password(password):
            reason = "bad_password"
        else:
            return None, user

        if reason != "bad_password":
            # run the hasher anyway so timing does not reveal which names exist
            user_model().set_password(password)
        return reason, None
