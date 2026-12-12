"""Expire pending invitations that are past their expiry date."""

from django.core.management.base import BaseCommand

from lumin8_auth import services
from lumin8_auth.models import Invitation


class Command(BaseCommand):
    help = "Mark pending invitations past their expiry as expired."

    def handle(self, *args, **options):
        count = services.expire_due(Invitation.objects.filter(status="pending"))
        self.stdout.write(f"expired={count}")
