import logging

from django.conf import settings
from django.db.models.signals import pre_delete

from lumin8_storage import delete_mode

logger = logging.getLogger("lumin8_storage")


def tolerant_attachments_pre_delete(sender, **kwargs):
    """
    Calls upstream ``tcms.signals.handle_attachments_pre_delete`` in tolerant
    delete mode: when Azure is unavailable the parent object (and its attachment
    rows) are still deleted and every blob left behind is logged (FR-012b).
    """
    from tcms.signals import (  # pylint: disable=import-outside-toplevel
        handle_attachments_pre_delete,
    )

    with delete_mode.tolerant():
        handle_attachments_pre_delete(sender, **kwargs)


def attachment_senders():
    """
    Models whose ``pre_delete`` upstream connects to
    ``tcms.signals.handle_attachments_pre_delete``.
    """
    # pylint: disable=import-outside-toplevel
    from tcms.testcases.models import TestCase
    from tcms.testplans.models import TestPlan
    from tcms.testruns.models import TestExecution, TestRun

    senders = [TestPlan, TestCase, TestRun, TestExecution]
    if "tcms.bugs.apps.AppConfig" in settings.INSTALLED_APPS:
        from tcms.bugs.models import Bug

        senders.append(Bug)
    return senders


def install_tolerant_receivers():
    """
    Swap the upstream receiver for the tolerant wrapper using Django's public
    Signal API. Returns ``{model name: True if upstream receiver was found}``.
    """
    from tcms.signals import (  # pylint: disable=import-outside-toplevel
        handle_attachments_pre_delete,
    )

    result = {}
    for sender in attachment_senders():
        disconnected = pre_delete.disconnect(
            handle_attachments_pre_delete, sender=sender
        )
        if not disconnected:
            logger.error(
                "upstream handle_attachments_pre_delete not connected for %s",
                sender.__name__,
            )
        pre_delete.connect(
            tolerant_attachments_pre_delete,
            sender=sender,
            dispatch_uid=f"lumin8-tolerant-{sender.__name__}",
        )
        result[sender.__name__] = disconnected
    return result
