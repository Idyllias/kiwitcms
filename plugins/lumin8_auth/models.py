"""
Overlay tables (data-model.md). Upstream ``auth.User`` and ``auth.Group`` are only
referenced; their schema is never changed.
"""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

INVITATION_DAYS = 30
SERVICE_ACCOUNT_DAYS = 365
EXPIRING_SOON_DAYS = 14


class DirectoryLink(models.Model):
    """One Entra identity (tenant + object id) per Kiwi account (FR-003)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="directorylink",
    )
    tenant_id = models.UUIDField()
    object_id = models.UUIDField()
    linked_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "object_id"], name="lumin8_auth_link_identity"
            ),
        ]

    def clean(self):
        if ServiceAccount.objects.filter(user_id=self.user_id).exists():
            raise ValidationError("A service account cannot be linked to a person")

    def __str__(self):
        return f"{self.user_id} -> {self.object_id}"


class InvitationStatus(models.TextChoices):
    PENDING = "pending", "pending"
    ACCEPTED = "accepted", "accepted"
    CANCELLED = "cancelled", "cancelled"
    EXPIRED = "expired", "expired"


class InvitationKind(models.TextChoices):
    MEMBER = "member", "member"
    GUEST = "guest", "guest"


class Invitation(models.Model):
    Status = InvitationStatus
    Kind = InvitationKind

    email = models.EmailField(max_length=254)
    display_name = models.CharField(max_length=256, blank=True)
    groups = models.ManyToManyField(Group, related_name="+")
    existing_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    tenant_id = models.UUIDField()
    object_id = models.UUIDField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    sent_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-sent_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["object_id"],
                condition=Q(status="pending"),
                name="lumin8_auth_inv_pending_oid",
            ),
            models.UniqueConstraint(
                Lower("email"),
                condition=Q(status="pending"),
                name="lumin8_auth_inv_pending_email",
            ),
            models.UniqueConstraint(
                fields=["existing_user"],
                condition=Q(status__in=["pending", "accepted"]),
                name="lumin8_auth_inv_existing_user",
            ),
        ]

    @property
    def is_expired(self):
        return self.status == self.Status.PENDING and self.expires_at <= timezone.now()

    @staticmethod
    def expiry_from(sent_at):
        return sent_at + timedelta(days=INVITATION_DAYS)

    def __str__(self):
        return f"{self.email} ({self.status})"


class AccessRecord(models.Model):
    """Who invited a person and who last changed their access (FR-026a)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="accessrecord",
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    invited_at = models.DateTimeField(null=True, blank=True)
    access_changed_at = models.DateTimeField(default=timezone.now)
    access_changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    def __str__(self):
        return f"access record for {self.user_id}"


class ServiceAccount(models.Model):
    """A non-person account allowed to log in to the API with a password (FR-025a)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="serviceaccount",
    )
    description = models.CharField(max_length=256, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(default=timezone.now)
    password_rotated_at = models.DateTimeField(default=timezone.now)
    password_expires_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["user__username"]

    @property
    def expired(self):
        return (
            self.password_expires_at is not None
            and self.password_expires_at < timezone.now()
        )

    @property
    def expiring_soon(self):
        if self.password_expires_at is None or self.expired:
            return False
        return self.password_expires_at <= timezone.now() + timedelta(
            days=EXPIRING_SOON_DAYS
        )

    def __str__(self):
        return f"service account {self.user_id}"


class ApiLoginFailure(models.Model):
    address = models.GenericIPAddressField()
    username = models.CharField(max_length=150, blank=True)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [
            models.Index(fields=["address", "at"], name="lumin8_auth_fail_addr_at"),
        ]

    def __str__(self):
        return f"{self.address} at {self.at}"


class ApiLoginBlock(models.Model):
    address = models.GenericIPAddressField(unique=True)
    blocked_until = models.DateTimeField()

    def __str__(self):
        return f"{self.address} until {self.blocked_until}"
