"""
Business rules for sign-in, invitations, access changes and service accounts.

Views, the middleware and the management commands call these; they never write the
overlay tables themselves. Every state change emits an audit event (research R13).
"""

# pylint: disable=too-many-lines

import secrets
from datetime import datetime, time, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import (
    ImproperlyConfigured,
    PermissionDenied,
    ValidationError,
)
from django.core.validators import EmailValidator
from django.db import IntegrityError, router, transaction
from django.db.models import ProtectedError, Q
from django.db.models.deletion import Collector, RestrictedError
from django.utils import timezone

from lumin8_auth import graph
from lumin8_auth.audit import audit
from lumin8_auth.conf import current
from lumin8_auth.models import (
    SERVICE_ACCOUNT_DAYS,
    AccessRecord,
    DirectoryLink,
    Invitation,
    ServiceAccount,
)
from lumin8_auth.permissions import ADMIN_GROUP, has_admin_rights, is_service_account

User = get_user_model()

TOUCH_INTERVAL = timedelta(minutes=5)
LAST_ADMIN_MESSAGE = "At least one active administrator must remain"
OWNS_RECORDS_MESSAGE = "Account owns records; disable it instead"
DEFAULT = object()  # "use the default expiry"

# apps whose rows go away with a service account without losing any test data
DISPOSABLE_APPS = frozenset(
    {"auth", "lumin8_auth", "guardian", "admin", "sessions", "contenttypes"}
)


class LastAdministrator(PermissionDenied):
    def __init__(self):
        super().__init__(LAST_ADMIN_MESSAGE)


def _group_names(groups):
    names = []
    for group in groups:
        names.append(group.name)
    return names


def _actor_user(actor):
    return actor if getattr(actor, "pk", None) else None


def anonymous_username():
    return getattr(settings, "ANONYMOUS_USER_NAME", "AnonymousUser")


def people():
    """Every account that is not a service account (guardian's anonymous user excluded)."""
    return User.objects.filter(serviceaccount__isnull=True).exclude(
        username=anonymous_username()
    )


# --------------------------------------------------------------------------
# sign-in
# --------------------------------------------------------------------------
def username_for(email):
    base = (email or "").strip().lower()[:140] or "user"
    candidate = base
    number = 2
    while User.objects.filter(username__iexact=candidate).exists():
        candidate = f"{base}-{number}"
        number += 1
    return candidate


def refresh_profile(user, principal):
    """Keep name and email in step with the directory (FR-004)."""
    changed = []
    if principal.name:
        first, _, last = principal.name.partition(" ")
        first, last = first[:150], last.strip()[:150]
        if user.first_name != first:
            user.first_name = first
            changed.append("first_name")
        if user.last_name != last:
            user.last_name = last
            changed.append("last_name")
    if principal.email and user.email != principal.email:
        user.email = principal.email
        changed.append("email")
    if changed:
        user.save(update_fields=changed)
    return changed


def touch_link(link):
    now = timezone.now()
    if link.last_seen_at and link.last_seen_at >= now - TOUCH_INTERVAL:
        return  # fresh enough: skip the round trip
    # one conditional UPDATE: no read first, and no history on these tables
    stale = Q(last_seen_at__isnull=True) | Q(last_seen_at__lt=now - TOUCH_INTERVAL)
    queryset = DirectoryLink.objects.filter(pk=link.pk).filter(stale)
    queryset.update(last_seen_at=now)  # pylint: disable=objects-update-used


def expire_due(queryset):
    """Mark pending invitations past their expiry as expired. Returns the count."""
    now = timezone.now()
    count = 0
    for invitation in queryset.filter(
        status=Invitation.Status.PENDING, expires_at__lte=now
    ):
        # compare-and-set, so two requests cannot both log the expiry
        updated = Invitation.objects.filter(  # pylint: disable=objects-update-used
            pk=invitation.pk, status=Invitation.Status.PENDING
        ).update(status=Invitation.Status.EXPIRED)
        if updated:
            count += 1
            audit("invite_expired", target=invitation.email, invitation=invitation.pk)
    return count


def _refuse_service_account(user):
    if user is not None and is_service_account(user):
        raise ValidationError("A service account cannot be linked to a person")


def claim_invitation(principal):
    """
    Claim the pending invitation resolved to this directory identity (FR-014). The match
    is tenant + object id only, never email. Returns the user, or None.
    """
    expire_due(
        Invitation.objects.filter(
            tenant_id=principal.tenant_id, object_id=principal.object_id
        )
    )
    try:
        with transaction.atomic():
            invitation = (
                Invitation.objects.select_for_update()
                .filter(
                    status=Invitation.Status.PENDING,
                    tenant_id=principal.tenant_id,
                    object_id=principal.object_id,
                    expires_at__gt=timezone.now(),
                )
                .first()
            )
            if invitation is None:
                return None

            user = invitation.existing_user
            if user is not None and (
                not user.is_active
                or is_service_account(user)
                or DirectoryLink.objects.filter(user=user).exists()
            ):
                return None
            email = principal.email or invitation.email
            if user is None:
                user = User(username=username_for(email), email=email)
                if principal.name:
                    first, _, last = principal.name.partition(" ")
                    user.first_name, user.last_name = first[:150], last.strip()[:150]
            user.set_unusable_password()
            user.save()
            user.groups.set(invitation.groups.all())

            now = timezone.now()
            DirectoryLink.objects.create(
                user=user,
                tenant_id=principal.tenant_id,
                object_id=principal.object_id,
                linked_at=now,
                last_seen_at=now,
            )
            AccessRecord.objects.update_or_create(
                user=user,
                defaults={
                    "invited_by": invitation.invited_by,
                    "invited_at": invitation.sent_at,
                },
            )
            invitation.status = Invitation.Status.ACCEPTED
            invitation.accepted_at = now
            invitation.accepted_user = user
            invitation.save(update_fields=["status", "accepted_at", "accepted_user"])
            audit(
                "invite_accepted",
                actor=principal.object_id,
                target=user,
                invitation=invitation.pk,
            )
            return user
    except IntegrityError:
        # another request linked this identity first: use its result
        link = (
            DirectoryLink.objects.select_related("user")
            .filter(tenant_id=principal.tenant_id, object_id=principal.object_id)
            .first()
        )
        if link and link.user.is_active:
            return link.user
        return None


def resolve_web_user(principal):  # pylint: disable=too-many-return-statements
    """
    Map a platform principal to an active Kiwi account (research R5).
    Returns ``(user, outcome)``; ``user`` is None when access is refused and
    ``outcome`` is then the refusal reason.
    """
    config = current()
    if principal.tenant_id != config.tenant_id:
        return None, "foreign_tenant"

    found = _linked_outcome(principal)
    if found is not None:
        return found

    user = claim_invitation(principal)
    if user is not None:
        return user, "claimed"

    if config.bootstrap_oid and principal.object_id == config.bootstrap_oid:
        try:
            return bootstrap_admin(principal, config.bootstrap_username), "bootstrap"
        except IntegrityError:
            # a parallel first request linked this identity first: use its result
            found = _linked_outcome(principal)
            if found is not None:
                return found
            raise

    # a parallel request may have claimed the invitation after the first lookup
    found = _linked_outcome(principal)
    if found is not None:
        return found
    return None, "not_invited"


def _linked_outcome(principal):
    """``(user, "linked")`` or ``(None, "removed")`` for a linked identity, else None."""
    link = (
        DirectoryLink.objects.select_related("user", "user__serviceaccount")
        .filter(tenant_id=principal.tenant_id, object_id=principal.object_id)
        .first()
    )
    if link is None:
        return None
    if link.user.is_active and not is_service_account(link.user):
        return link.user, "linked"
    return None, "removed"


def bootstrap_admin(principal, username=None, actor="principal"):
    """Link the directory identity and make it a superuser (FR-020). Idempotent."""
    with transaction.atomic():
        link = (
            DirectoryLink.objects.select_for_update()
            .select_related("user")
            .filter(tenant_id=principal.tenant_id, object_id=principal.object_id)
            .first()
        )
        if link is not None:
            user = link.user
        elif username:
            user = User.objects.filter(username=username).first() or User(
                username=username, email=principal.email
            )
        else:
            email = principal.email or f"{principal.object_id}@unknown"
            user = User(username=username_for(email), email=principal.email)
            if principal.name:
                first, _, last = principal.name.partition(" ")
                user.first_name, user.last_name = first[:150], last.strip()[:150]

        if user.pk:
            _refuse_service_account(user)
            other = DirectoryLink.objects.filter(user=user).first()
            if other is not None and link is None:
                raise ValidationError(
                    f"{user.username} is already linked to another directory identity"
                )

        user.is_superuser = True
        user.is_staff = True
        user.is_active = True
        user.set_unusable_password()
        user.save()

        if link is None:
            now = timezone.now()
            DirectoryLink.objects.create(
                user=user,
                tenant_id=principal.tenant_id,
                object_id=principal.object_id,
                linked_at=now,
                last_seen_at=now,
            )
        AccessRecord.objects.get_or_create(user=user)
        audit(
            "bootstrap_admin_linked",
            actor=actor,
            target=user,
            oid=principal.object_id,
        )
        return user


def dev_user(config):
    """The fake local user for ``LUMIN8_AUTH_MODE=dev`` (FR-021)."""
    superuser = False
    groups = []
    for name in config.dev_groups:
        if name.lower() == "superuser":
            superuser = True
            continue
        group = Group.objects.filter(name=name).first()
        if group is None:
            raise ImproperlyConfigured(
                f"LUMIN8_DEV_USER_GROUPS names a group that does not exist: {name}"
            )
        groups.append(group)

    user, created = User.objects.get_or_create(
        username=config.dev_email, defaults={"email": config.dev_email}
    )
    changed = created
    if created:
        user.set_unusable_password()
    if user.is_superuser != superuser or user.is_staff != superuser:
        user.is_superuser = user.is_staff = superuser
        changed = True
    if not user.is_active:
        user.is_active = True
        changed = True
    if changed:
        user.save()
    if {g.pk for g in user.groups.all()} != {g.pk for g in groups}:
        user.groups.set(groups)
    return user


# --------------------------------------------------------------------------
# access changes and the last-administrator guard (FR-009, FR-011)
# --------------------------------------------------------------------------
def active_admins():
    """
    Active people who are superusers or in the Administrator group and can sign in
    (have a directory link). Password-only accounts do not count in entra mode.
    """
    return (
        people()
        .filter(is_active=True, directorylink__isnull=False)
        .filter(Q(is_superuser=True) | Q(groups__name=ADMIN_GROUP))
    )


def ensure_admin_remains(excluding_user, actor=None):
    """
    Refuse a change that would leave no active administrator once ``excluding_user``
    stops being one. Call inside the transaction that applies the change.
    """
    admin_ids = list(active_admins().values_list("pk", flat=True).distinct())
    # lock the candidates so two concurrent demotions cannot both pass
    list(User.objects.select_for_update().filter(pk__in=admin_ids).only("pk"))
    remaining = set(admin_ids) - {excluding_user.pk}
    if not remaining:
        audit("last_admin_protected", actor=actor, target=excluding_user)
        raise LastAdministrator()


def _record_change(user, actor):
    record, _ = AccessRecord.objects.get_or_create(user=user)
    record.access_changed_at = timezone.now()
    record.access_changed_by = _actor_user(actor)
    record.save(update_fields=["access_changed_at", "access_changed_by"])


def _is_admin_now(user):
    return user.is_active and has_admin_rights(user)


def set_access(user, active, actor):
    with transaction.atomic():
        if not active and _is_admin_now(user):
            ensure_admin_remains(user, actor)
        if user.is_active != active:
            user.is_active = active
            user.save(update_fields=["is_active"])
        _record_change(user, actor)
        audit(
            "access_restored" if active else "access_removed", actor=actor, target=user
        )


def change_groups(user, groups, actor):
    groups = list(groups)
    with transaction.atomic():
        before = sorted(g.name for g in user.groups.all())
        after = sorted(g.name for g in groups)
        loses_admin = (
            _is_admin_now(user) and not user.is_superuser and ADMIN_GROUP not in after
        )
        if loses_admin:
            ensure_admin_remains(user, actor)
        if before != after:
            user.groups.set(groups)
        _record_change(user, actor)
        audit("groups_changed", actor=actor, target=user, before=before, after=after)


# --------------------------------------------------------------------------
# invitations (FR-012 - FR-019)
# --------------------------------------------------------------------------
def _validate_email(email):
    email = (email or "").strip().lower()
    try:
        EmailValidator()(email)
    except ValidationError:
        raise ValidationError("Enter a valid email address") from None
    return email


def link_target_problem(user, ignore_invitation=None):
    """Why ``user`` cannot be the account an invitation links to, or None (FR-016)."""
    if not user.is_active:
        return "inactive"
    if is_service_account(user):
        return "service_account"
    if DirectoryLink.objects.filter(user=user).exists():
        return "linked"
    open_invitations = Invitation.objects.filter(
        existing_user=user,
        status__in=[Invitation.Status.PENDING, Invitation.Status.ACCEPTED],
    )
    if ignore_invitation is not None:
        open_invitations = open_invitations.exclude(pk=ignore_invitation.pk)
    if open_invitations.exists():
        return "already_invited"
    return None


def linkable_users():
    """Accounts that may be chosen as an invitation's existing account."""
    open_ids = Invitation.objects.filter(
        existing_user__isnull=False,
        status__in=[Invitation.Status.PENDING, Invitation.Status.ACCEPTED],
    ).values_list("existing_user_id", flat=True)
    return (
        people()
        .filter(is_active=True, directorylink__isnull=True)
        .exclude(pk__in=open_ids)
        .order_by("username")
    )


def _require_directory_config():
    config = current()
    for key, value in (
        ("LUMIN8_ENTRA_TENANT_ID", config.tenant_id),
        ("LUMIN8_AUTH_PUBLIC_URL", config.public_url),
    ):
        if not value:
            raise ImproperlyConfigured(f"{key} is required to send invitations")
    return config


def _refuse_taken_identity(config, object_id):
    if DirectoryLink.objects.filter(
        tenant_id=config.tenant_id, object_id=object_id
    ).exists():
        raise ValidationError("This person already has access")
    if Invitation.objects.filter(
        status=Invitation.Status.PENDING, object_id=object_id
    ).exists():
        raise ValidationError("This person already has a pending invitation")


def invite(  # pylint: disable=too-many-arguments
    email, display_name, groups, existing_user=None, actor=None
):
    """
    Resolve the address in the directory, send a guest invitation when it is not there,
    then record the pending invitation. A Graph failure raises and writes nothing (FR-019).
    """
    config = _require_directory_config()
    email = _validate_email(email)
    groups = list(groups)
    if not groups:
        raise ValidationError("Choose at least one group")
    if existing_user is not None:
        problem = link_target_problem(existing_user)
        if problem:
            raise ValidationError(f"That account cannot be linked ({problem})")
    if Invitation.objects.filter(
        status=Invitation.Status.PENDING, email__iexact=email
    ).exists():
        raise ValidationError("A pending invitation for this address already exists")

    client = graph.get_client()
    person = client.lookup(email)
    if person is not None:
        kind = Invitation.Kind.MEMBER
        _refuse_taken_identity(config, person.id)
    else:
        person = client.invite(email, display_name)
        kind = Invitation.Kind.GUEST
        _refuse_taken_identity(config, person.id)

    now = timezone.now()
    try:
        with transaction.atomic():
            invitation = Invitation.objects.create(
                email=email,
                display_name=(display_name or person.name or "")[:256],
                existing_user=existing_user,
                kind=kind,
                tenant_id=config.tenant_id,
                object_id=person.id,
                invited_by=_actor_user(actor),
                sent_at=now,
                expires_at=Invitation.expiry_from(now),
            )
            invitation.groups.set(groups)
    except IntegrityError:
        raise ValidationError(
            "A pending invitation for this person already exists"
        ) from None
    audit(
        "invite_sent",
        actor=actor or "cli",
        target=email,
        kind=kind,
        groups=_group_names(groups),
    )
    return invitation


def resend(invitation, actor):
    if invitation.status not in (Invitation.Status.PENDING, Invitation.Status.EXPIRED):
        raise ValidationError("Only pending or expired invitations can be resent")
    if invitation.kind == Invitation.Kind.GUEST:
        graph.get_client().invite(invitation.email, invitation.display_name)
    now = timezone.now()
    try:
        with transaction.atomic():
            invitation.status = Invitation.Status.PENDING
            invitation.sent_at = now
            invitation.expires_at = Invitation.expiry_from(now)
            invitation.save(update_fields=["status", "sent_at", "expires_at"])
    except IntegrityError:
        raise ValidationError(
            "Another pending invitation for this person already exists"
        ) from None
    audit("invite_resent", actor=actor, target=invitation.email)
    return invitation


def cancel(invitation, actor):
    if invitation.status != Invitation.Status.PENDING:
        raise ValidationError("Only pending invitations can be cancelled")
    invitation.status = Invitation.Status.CANCELLED
    invitation.cancelled_by = _actor_user(actor)
    invitation.cancelled_at = timezone.now()
    invitation.save(update_fields=["status", "cancelled_by", "cancelled_at"])
    audit("invite_cancelled", actor=actor, target=invitation.email)
    return invitation


# --------------------------------------------------------------------------
# bulk invite (FR-016a, research R12)
# --------------------------------------------------------------------------
def _email_problem(user):
    try:
        EmailValidator()((user.email or "").strip())
    except ValidationError:
        return "no_valid_email"
    return None


def bulk_candidates():
    """``(eligible, not_invitable)``; the second is a list of ``(user, reason)``."""
    eligible, not_invitable = [], []
    for user in linkable_users().prefetch_related("groups"):
        reason = _email_problem(user)
        if reason:
            not_invitable.append((user, reason))
        else:
            eligible.append(user)
    return eligible, not_invitable


def bulk_invite(user_ids, actor, dry_run=False):
    result = {"sent": [], "skipped": [], "failed": []}
    for user_id in user_ids:
        user = User.objects.filter(pk=user_id).first()
        if user is None or user.username == anonymous_username():
            result["skipped"].append({"id": user_id, "reason": "not_found"})
            continue
        reason = link_target_problem(user) or _email_problem(user)
        if reason is None and not user.groups.exists():
            reason = "no_groups"
        if reason:
            result["skipped"].append({"id": user_id, "reason": reason})
            continue
        try:
            if dry_run:
                person = graph.get_client().lookup(user.email.strip().lower())
                kind = Invitation.Kind.MEMBER if person else Invitation.Kind.GUEST
            else:
                kind = invite(
                    user.email,
                    user.get_full_name(),
                    user.groups.all(),
                    existing_user=user,
                    actor=actor,
                ).kind
        except graph.DirectoryRejected as err:
            result["failed"].append({"id": user_id, "reason": err.reason})
            continue
        except graph.DirectoryUnavailable:
            result["failed"].append(
                {"id": user_id, "reason": "The directory is unavailable"}
            )
            continue
        except ValidationError as err:
            result["skipped"].append(
                {"id": user_id, "reason": "already_invited", "detail": err.messages[0]}
            )
            continue
        result["sent"].append({"id": user_id, "username": user.username, "kind": kind})
    return result


# --------------------------------------------------------------------------
# service accounts (FR-025a)
# --------------------------------------------------------------------------
def generate_password():
    return secrets.token_urlsafe(32)


def end_of_day(day):
    """Last second of ``day`` in the project's time convention (naive when USE_TZ is off)."""
    value = datetime.combine(day, time(23, 59, 59))
    return timezone.make_aware(value) if settings.USE_TZ else value


def _resolve_expiry(expires_at, now):
    return default_expiry(now) if expires_at is DEFAULT else expires_at


def default_expiry(start=None):
    return (start or timezone.now()) + timedelta(days=SERVICE_ACCOUNT_DAYS)


def _check_service_account_groups(groups):
    if any(group.name == ADMIN_GROUP for group in groups):
        raise ValidationError(
            "The Administrator group cannot be given to a service account"
        )


def create_service_account(  # pylint: disable=too-many-arguments
    name, groups, expires_at=DEFAULT, description="", actor=None
):
    name = (name or "").strip()
    groups = list(groups)
    if not name:
        raise ValidationError("Enter a name")
    User.username_validator(name)
    if len(name) > 150:
        raise ValidationError("The name is too long")
    if User.objects.filter(username__iexact=name).exists():
        raise ValidationError("A user with this name already exists")
    _check_service_account_groups(groups)

    password = generate_password()
    now = timezone.now()
    with transaction.atomic():
        user = User(username=name, is_active=True, is_superuser=False, is_staff=False)
        user.set_password(password)
        user.save()
        user.groups.set(groups)
        ServiceAccount.objects.create(
            user=user,
            description=(description or "")[:256],
            created_by=_actor_user(actor),
            created_at=now,
            password_rotated_at=now,
            password_expires_at=(_resolve_expiry(expires_at, now)),
        )
    audit(
        "sa_created",
        actor=actor or "cli",
        target=user,
        groups=_group_names(groups),
    )
    return user, password


def rotate_service_account(account, expires_at=DEFAULT, actor=None):
    password = generate_password()
    now = timezone.now()
    with transaction.atomic():
        user = account.user
        user.set_password(password)
        user.save(update_fields=["password"])
        account.password_rotated_at = now
        account.password_expires_at = _resolve_expiry(expires_at, now)
        account.save(update_fields=["password_rotated_at", "password_expires_at"])
    audit("sa_rotated", actor=actor or "cli", target=account.user)
    return password


def set_service_account_active(account, active, actor=None):
    user = account.user
    if user.is_active != active:
        user.is_active = active
        user.save(update_fields=["is_active"])
    audit("sa_enabled" if active else "sa_disabled", actor=actor or "cli", target=user)


def update_service_account(account, groups, expires_at):
    groups = list(groups)
    _check_service_account_groups(groups)
    with transaction.atomic():
        account.user.groups.set(groups)
        account.password_expires_at = expires_at
        account.save(update_fields=["password_expires_at"])


def owns_records(user):
    """True when deleting ``user`` would delete or orphan upstream test data."""
    collector = Collector(using=router.db_for_write(User))
    try:
        collector.collect([user])
    except (ProtectedError, RestrictedError):
        return True
    for model, instances in collector.data.items():
        if model._meta.app_label not in DISPOSABLE_APPS and instances:
            return True
    for objects in collector.fast_deletes:
        model = getattr(objects, "model", None)
        if model is None or model._meta.app_label in DISPOSABLE_APPS:
            continue
        if objects.exists():
            return True
    return False


def delete_service_account(account, actor=None):
    user = account.user
    if owns_records(user):
        raise ValidationError(OWNS_RECORDS_MESSAGE)
    username = user.username
    try:
        with transaction.atomic():
            user.delete()
    except (ProtectedError, RestrictedError):
        raise ValidationError(OWNS_RECORDS_MESSAGE) from None
    audit("sa_deleted", actor=actor or "cli", target=username)
