"""
Per-address API login throttling (FR-025e, research R8): 10 failures within 15 min block
the source address for 15 min. Stored in the database so every worker and replica sees it.
Accounts are never locked.
"""

import ipaddress
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from lumin8_auth.audit import audit
from lumin8_auth.conf import current
from lumin8_auth.models import ApiLoginBlock, ApiLoginFailure

WINDOW = timedelta(minutes=15)
LIMIT = 10


def _valid_ip(value):
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


def client_address(request):
    remote = _valid_ip(request.META.get("REMOTE_ADDR")) or "0.0.0.0"  # nosec B104
    hops = current().proxy_hops
    if hops == 0:
        return remote
    entries = []
    for item in request.META.get("HTTP_X_FORWARDED_FOR", "").split(","):
        if item.strip():
            entries.append(item.strip())
    if len(entries) < hops:
        return remote
    return _valid_ip(entries[-hops]) or remote


def is_blocked(address):
    now = timezone.now()
    ApiLoginBlock.objects.filter(blocked_until__lte=now).delete()
    return ApiLoginBlock.objects.filter(address=address, blocked_until__gt=now).exists()


def record_failure(address, username):
    now = timezone.now()
    with transaction.atomic():
        ApiLoginFailure.objects.create(address=address, username=username[:150], at=now)
        ApiLoginFailure.objects.filter(at__lt=now - WINDOW).delete()
        count = ApiLoginFailure.objects.filter(
            address=address, at__gte=now - WINDOW
        ).count()
        if count >= LIMIT:
            ApiLoginBlock.objects.update_or_create(
                address=address, defaults={"blocked_until": now + WINDOW}
            )
            audit("api_address_blocked", ip=address, failures=count)
