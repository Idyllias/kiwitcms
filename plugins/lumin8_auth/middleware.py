"""
``IdentityMiddleware`` (research R5, R7, R9, R10): placed right after Django's
``AuthenticationMiddleware`` by ``conf.apply`` in ``entra`` and ``dev`` modes.

Every request is first classed by path:

- **api** (``LUMIN8_AUTH_API_PATHS``): the Django session is the only identity.
  ``X-MS-*`` headers are never read (FR-025f).
- **public** (the signed-out page): anonymous; ``X-MS-*`` never read.
- **web** (everything else): the platform principal, trusted only while the probe says
  platform sign-in is on (FR-002).
"""

import logging
import threading
from datetime import timedelta

from django.contrib.auth import login, logout
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from lumin8_auth import principal as principal_mod
from lumin8_auth import probe, services, throttle
from lumin8_auth.audit import audit
from lumin8_auth.conf import ENTRA_BACKEND, current
from lumin8_auth.models import ServiceAccount
from lumin8_auth.permissions import has_admin_rights, is_service_account

logger = logging.getLogger("lumin8_auth")

LOGIN_PATH = "/accounts/login/"
LOGOUT_PATH = "/accounts/logout/"
SIGNED_OUT_PATH = "/lumin8_auth/signed-out/"
ENTRA_LOGOUT_URL = f"/.auth/logout?post_logout_redirect_uri={SIGNED_OUT_PATH}"
# stock password pages that make no sense with platform sign-in (FR-005)
PASSWORD_PAGE_PREFIXES = (
    "/accounts/register/",
    "/accounts/passwordreset/",
    "/admin/login/",
    "/admin/password_change/",
)
PUBLIC_PATHS = (SIGNED_OUT_PATH,)
SA_TOUCH_INTERVAL = timedelta(minutes=5)

_warning = {"done": False}
_warning_lock = threading.Lock()


def classify(path, config=None):
    config = config or current()
    if path.startswith(config.api_paths):
        return "api"
    if path in PUBLIC_PATHS:
        return "public"
    return "web"


def reset_warning():
    with _warning_lock:
        _warning["done"] = False


class IdentityMiddleware:  # pylint: disable=too-few-public-methods
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        config = current()
        if not config.active:
            return self.get_response(request)
        kind = classify(request.path, config)
        if kind == "api":
            return self._api(request, config)
        if kind == "public":
            return self._public(request)
        return self._web(request, config)

    # -- API ----------------------------------------------------------------
    def _api(self, request, config):
        user = request.user
        if user.is_authenticated:
            if is_service_account(user):
                account = user.serviceaccount
                if account.expired or has_admin_rights(user):
                    logout(request)
                else:
                    now = timezone.now()
                    # one conditional UPDATE, no read first (at most every 5 min)
                    ServiceAccount.objects.filter(  # pylint: disable=objects-update-used
                        pk=account.pk
                    ).filter(
                        Q(last_used_at__isnull=True)
                        | Q(last_used_at__lt=now - SA_TOUCH_INTERVAL)
                    ).update(
                        last_used_at=now
                    )
            elif config.mode == "entra" and not probe.is_platform_auth_on():
                logout(request)
        return self.get_response(request)

    # -- public ---------------------------------------------------------------
    def _public(self, request):
        request.user = AnonymousUser()
        return self.get_response(request)

    # -- web ------------------------------------------------------------------
    def _web(self, request, config):  # pylint: disable=too-many-return-statements
        path = request.path
        if path == LOGOUT_PATH:
            return self._logout(request, config)
        if path == LOGIN_PATH:
            return HttpResponseRedirect(self._safe_next(request))
        if path.startswith(PASSWORD_PAGE_PREFIXES):
            return HttpResponseRedirect("/")

        if config.mode == "dev":
            user = services.dev_user(config)
            if request.user.pk != user.pk:
                login(request, user, backend=ENTRA_BACKEND)
            return self.get_response(request)

        self._warn_without_admin(config)
        if not probe.is_platform_auth_on():
            return self._unavailable(request)

        try:
            principal = principal_mod.parse(request.META)
        except principal_mod.BadPrincipal as err:
            return self._no_access(request, None, "bad_principal", detail=err.reason)

        try:
            user, outcome = services.resolve_web_user(principal)
        except ValidationError:
            # e.g. the bootstrap username belongs to a service account or to an
            # account already linked to another identity
            return self._no_access(request, principal, "bootstrap_conflict")
        if user is None:
            return self._no_access(request, principal, outcome)

        if not request.user.is_authenticated or request.user.pk != user.pk:
            login(request, user, backend=ENTRA_BACKEND)
            audit(
                "signin",
                actor=user,
                ip=throttle.client_address(request),
                oid=principal.object_id,
                outcome=outcome,
            )
        services.refresh_profile(user, principal)
        services.touch_link(user.directorylink)
        return self.get_response(request)

    def _logout(self, request, config):
        """Stock LogoutView runs (POST, CSRF, logout()); only its redirect changes."""
        response = self.get_response(request)
        if response.status_code in (301, 302, 303):
            response["Location"] = (
                SIGNED_OUT_PATH if config.mode == "dev" else ENTRA_LOGOUT_URL
            )
        return response

    @staticmethod
    def _safe_next(request):
        target = request.GET.get("next") or request.POST.get("next") or ""
        if target.startswith("/") and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return target
        return "/"

    @staticmethod
    def _warn_without_admin(config):
        if _warning["done"]:
            return
        with _warning_lock:
            if _warning["done"]:
                return
            _warning["done"] = True
        if config.bootstrap_oid:
            return
        if not services.active_admins().exists():
            logger.warning(
                "lumin8_auth: no administrator can sign in; set LUMIN8_BOOTSTRAP_ADMIN_OID"
            )

    @staticmethod
    def _no_access(request, principal, reason, detail=None):
        ip = throttle.client_address(request)
        logout(request)
        extra = {"detail": detail} if detail else {}
        audit(
            "signin_refused",
            actor=principal.object_id if principal else None,
            ip=ip,
            reason=reason,
            **extra,
        )
        return render(
            request,
            "lumin8_auth/no_access.html",
            {"principal": principal, "REQUEST__NONAV": True},
            status=403,
        )

    @staticmethod
    def _unavailable(request):
        ip = throttle.client_address(request)
        logout(request)
        audit("identity_untrusted", ip=ip, probe=probe.last_status())
        probe.log_untrusted()
        return render(
            request,
            "lumin8_auth/unavailable.html",
            {"REQUEST__NONAV": True},
            status=503,
        )
