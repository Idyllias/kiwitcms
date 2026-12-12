"""
Overlay pages: the signed-out page (public) and the access-management pages
(administrators only, contracts/http.md). All business rules live in ``services``.
"""

# Function views behind ``admin_required`` (a group-or-superuser rule that stock
# permission codenames cannot express); the access pages are small and POST-driven.
# pylint: disable=class-based-view-required,missing-permission-required

import json

from django.contrib import messages
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db.models import Prefetch
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from lumin8_auth import graph, services
from lumin8_auth.forms import (
    InviteForm,
    PersonAccessForm,
    RotateForm,
    ServiceAccountChangeForm,
    ServiceAccountForm,
)
from lumin8_auth.models import DirectoryLink, Invitation, ServiceAccount
from lumin8_auth.permissions import admin_required, has_admin_rights

BATCH_LIMIT = 20
DIRECTORY_UNAVAILABLE = "The directory is unavailable. Try again in a minute."


def _access_url(tab=None):
    url = reverse("lumin8-auth-access")
    return f"{url}#{tab}" if tab else url


# --------------------------------------------------------------------------
# public
# --------------------------------------------------------------------------
@require_GET
def signed_out(request):
    return render(request, "lumin8_auth/signed_out.html", {"REQUEST__NONAV": True})


# --------------------------------------------------------------------------
# access pages
# --------------------------------------------------------------------------
@admin_required
@require_GET
def access_index(request):
    services.expire_due(Invitation.objects.all())
    people = (
        services.people()
        .select_related("directorylink", "accessrecord", "accessrecord__invited_by")
        .select_related("accessrecord__access_changed_by")
        .prefetch_related("groups")
        .order_by("username")
    )
    invitations = (
        Invitation.objects.select_related(
            "invited_by", "existing_user", "accepted_user"
        )
        .prefetch_related("groups")
        .order_by("-sent_at")
    )
    accounts = (
        ServiceAccount.objects.select_related("user", "created_by")
        .prefetch_related(Prefetch("user__groups"))
        .order_by("user__username")
    )
    service_accounts = []
    for account in accounts:
        service_accounts.append(
            {"account": account, "admin_rights": has_admin_rights(account.user)}
        )
    return render(
        request,
        "lumin8_auth/access.html",
        {
            "people": people,
            "invitations": invitations,
            "pending_count": invitations.filter(
                status=Invitation.Status.PENDING
            ).count(),
            "service_accounts": service_accounts,
        },
    )


@admin_required
@require_http_methods(["GET", "POST"])
def invite(request):
    form = InviteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            invitation = services.invite(
                data["email"],
                data["display_name"],
                data["groups"],
                existing_user=data["existing_user"],
                actor=request.user,
            )
        except graph.DirectoryRejected as err:
            form.add_error(
                None, _("The directory refused the invitation: %s") % err.reason
            )
        except graph.DirectoryUnavailable:
            form.add_error(None, _(DIRECTORY_UNAVAILABLE))
        except ValidationError as err:
            for message in err.messages:
                form.add_error(None, message)
        except ImproperlyConfigured as err:
            # a missing setting is for the operator to fix: say which one, not a 500
            form.add_error(None, str(err))
        else:
            messages.success(request, _("Invitation sent to %s") % invitation.email)
            return redirect(_access_url("invitations"))
    return render(request, "lumin8_auth/invite.html", {"form": form})


@admin_required
@require_GET
def directory_search(request):
    query = request.GET.get("q", "").strip()
    if len(query) < 3:
        return HttpResponseBadRequest("q must have at least 3 characters")
    try:
        people = graph.get_client().search(query)
    except (graph.DirectoryUnavailable, graph.DirectoryRejected):
        return JsonResponse({"results": [], "available": False})

    ids = []
    for found in people:
        ids.append(found.id)
    linked = {
        str(oid)
        for oid in DirectoryLink.objects.filter(object_id__in=ids).values_list(
            "object_id", flat=True
        )
    }
    invited = {
        str(oid)
        for oid in Invitation.objects.filter(
            object_id__in=ids, status=Invitation.Status.PENDING
        ).values_list("object_id", flat=True)
    }
    results = []
    for found in people[:10]:
        state = "none"
        if found.id in linked:
            state = "linked"
        elif found.id in invited:
            state = "invited"
        results.append(
            {
                "id": found.id,
                "name": found.name,
                "email": found.email,
                "guest": found.guest,
                "state": state,
            }
        )
    return JsonResponse({"results": results, "available": True})


@admin_required
@require_POST
def invitation_resend(request, pk):
    invitation = get_object_or_404(Invitation, pk=pk)
    try:
        services.resend(invitation, request.user)
    except graph.DirectoryRejected as err:
        messages.error(
            request, _("The directory refused the invitation: %s") % err.reason
        )
    except graph.DirectoryUnavailable:
        messages.error(request, _(DIRECTORY_UNAVAILABLE))
    except ValidationError as err:
        messages.error(request, err.messages[0])
    else:
        messages.success(request, _("Invitation resent to %s") % invitation.email)
    return redirect(_access_url("invitations"))


@admin_required
@require_POST
def invitation_cancel(request, pk):
    invitation = get_object_or_404(Invitation, pk=pk)
    try:
        services.cancel(invitation, request.user)
    except ValidationError as err:
        messages.error(request, err.messages[0])
    else:
        messages.success(request, _("Invitation to %s cancelled") % invitation.email)
    return redirect(_access_url("invitations"))


@admin_required
@require_http_methods(["GET", "POST"])
def person(request, user_id):
    target = get_object_or_404(services.people(), pk=user_id)
    if request.method == "POST":
        form = PersonAccessForm(request.POST)
        if form.is_valid():
            action = form.cleaned_data["action"]
            try:
                if action == "remove":
                    services.set_access(target, False, request.user)
                elif action == "restore":
                    services.set_access(target, True, request.user)
                else:
                    services.change_groups(
                        target, form.cleaned_data["groups"], request.user
                    )
            except services.LastAdministrator:
                form.add_error(None, services.LAST_ADMIN_MESSAGE)
            else:
                messages.success(request, _("Access updated for %s") % target.username)
                return redirect("lumin8-auth-person", user_id=target.pk)
    else:
        form = PersonAccessForm(initial={"groups": list(target.groups.all())})
    return render(
        request,
        "lumin8_auth/person.html",
        {
            "form": form,
            "person": target,
            "link": DirectoryLink.objects.filter(user=target).first(),
            "record": getattr(target, "accessrecord", None),
        },
    )


@admin_required
@require_GET
def bulk_invite_page(request):
    eligible, not_invitable = services.bulk_candidates()
    return render(
        request,
        "lumin8_auth/bulk_invite.html",
        {
            "eligible": eligible,
            "not_invitable": not_invitable,
            "batch_limit": BATCH_LIMIT,
        },
    )


@admin_required
@require_POST
def bulk_invite_batch(request):
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return HttpResponseBadRequest("body must be JSON")
    ids = body.get("user_ids") if isinstance(body, dict) else None
    if (
        not isinstance(ids, list)
        or not ids
        or len(ids) > BATCH_LIMIT
        or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
        or body.get("groups_mode", "keep") != "keep"
    ):
        return HttpResponseBadRequest(
            f"user_ids must be a list of 1 to {BATCH_LIMIT} integers"
        )
    try:
        return JsonResponse(services.bulk_invite(ids, request.user))
    except ImproperlyConfigured as err:
        return HttpResponseBadRequest(str(err))


# --------------------------------------------------------------------------
# service accounts
# --------------------------------------------------------------------------
def _password_once(request, account, password):
    response = render(
        request,
        "lumin8_auth/password_once.html",
        {"account": account, "password": password},
    )
    response["Cache-Control"] = "no-store"
    return response


@admin_required
@require_http_methods(["GET", "POST"])
def service_account_new(request):
    form = ServiceAccountForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            user, password = services.create_service_account(
                data["name"],
                data["groups"],
                expires_at=form.expires_at(),
                description=data["description"],
                actor=request.user,
            )
        except ValidationError as err:
            for message in err.messages:
                form.add_error(None, message)
        else:
            return _password_once(request, user.serviceaccount, password)
    return render(request, "lumin8_auth/service_account_form.html", {"form": form})


@admin_required
@require_http_methods(["GET", "POST"])
def service_account_detail(request, pk):
    account = get_object_or_404(ServiceAccount.objects.select_related("user"), pk=pk)
    if request.method == "POST":
        form = ServiceAccountChangeForm(request.POST)
        if form.is_valid():
            action = form.cleaned_data["action"]
            try:
                if action == "disable":
                    services.set_service_account_active(account, False, request.user)
                elif action == "enable":
                    services.set_service_account_active(account, True, request.user)
                else:
                    services.update_service_account(
                        account, form.cleaned_data["groups"], form.expires_at()
                    )
            except ValidationError as err:
                for message in err.messages:
                    form.add_error(None, message)
            else:
                messages.success(
                    request, _("Service account %s updated") % account.user.username
                )
                return redirect("lumin8-auth-service-account", pk=account.pk)
    else:
        form = ServiceAccountChangeForm(
            initial={
                "groups": list(account.user.groups.all()),
                "expires": (
                    account.password_expires_at.date()
                    if account.password_expires_at
                    else None
                ),
                "no_expiry": account.password_expires_at is None,
            }
        )
    return render(
        request,
        "lumin8_auth/service_account_detail.html",
        {
            "account": account,
            "form": form,
            "rotate_form": RotateForm(),
            "admin_rights": has_admin_rights(account.user),
        },
    )


@admin_required
@require_POST
def service_account_rotate(request, pk):
    account = get_object_or_404(ServiceAccount.objects.select_related("user"), pk=pk)
    form = RotateForm(request.POST)
    expires_at = services.DEFAULT
    if form.is_valid():
        expires_at = form.expires_at()
    elif not request.POST.get("expires") and not request.POST.get("no_expiry"):
        expires_at = services.DEFAULT
    else:
        messages.error(request, _("Choose a valid expiry date"))
        return redirect("lumin8-auth-service-account", pk=account.pk)
    password = services.rotate_service_account(account, expires_at, request.user)
    return _password_once(request, account, password)


@admin_required
@require_POST
def service_account_delete(request, pk):
    account = get_object_or_404(ServiceAccount.objects.select_related("user"), pk=pk)
    try:
        services.delete_service_account(account, request.user)
    except ValidationError as err:
        messages.error(request, err.messages[0])
        return redirect("lumin8-auth-service-account", pk=account.pk)
    messages.success(request, _("Service account deleted"))
    return redirect(_access_url("service-accounts"))
