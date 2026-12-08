# -*- coding: utf-8 -*-
# Copyright (c) 2019 Mariyan Garvanski <mgarvanski@gmail.com>
# Copyright (c) 2019-2026 Alexander Todorov <atodorov@otb.bg>
#
# Licensed under the GPL 2.0 or later: https://www.gnu.org/licenses/old-licenses/gpl-2.0.html

from datetime import datetime

from django.contrib.auth import get_user_model
from django.db import transaction

from tcms.signals import USER_DEACTIVATED_SIGNAL


def delete_user(user):
    """
    Delete user across DB schemas.
    """
    if hasattr(user, "tenant_set"):
        from django_tenants.utils import schema_context  # pylint: disable=E0401, C0415

        user_id = user.pk

        # using transactions b/c multiple schemas can refer to the same
        # user ID as FK references!
        with transaction.atomic():
            # delete user and all of its data across tenants
            for tenant in user.tenant_set.all():
                with schema_context(tenant.schema_name):
                    user.delete()
                    # reassign the ID b/c delete() sets it to None
                    user.pk = user_id

            # then delete everything from the public schema
            with schema_context("public"):
                user.delete()

    else:
        user.delete()


def would_remove_last_superuser(users):
    user_ids = []
    for user in users:
        if user.is_superuser:
            user_ids.append(user.pk)

    if not user_ids:
        return False

    superusers = get_user_model().objects.filter(is_superuser=True)
    return not superusers.exclude(pk__in=user_ids).exists()


def deactivate(user):
    """
    Deactivates a user account!
    """

    # will not allow password reset if activated again
    user.set_password(None)
    user.is_active = False
    user.is_staff = False
    user.is_superuser = False
    user.save()

    # clear all individual permissions
    user.user_permissions.clear()

    # clear all group assignments
    user.groups.clear()

    try:
        from oauth2_provider.models import (  # pylint: disable=E0401, C0415
            get_access_token_model,
        )
    except ImportError:
        pass
    else:
        # pylint: disable-next=objects-update-used
        get_access_token_model().objects.filter(user=user).update(
            expires=datetime(2001, 1, 1, 0, 0, 0)
        )

    USER_DEACTIVATED_SIGNAL.send(sender=None, user=user)
