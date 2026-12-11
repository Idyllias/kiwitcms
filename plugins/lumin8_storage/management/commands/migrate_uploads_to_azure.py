import os

from attachments.models import Attachment
from azure.core.exceptions import AzureError
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from lumin8_storage.exceptions import StorageUnavailable
from lumin8_storage.storage import AzureBlobStorage, file_digest

PROGRESS_EVERY = 100


def upload_error(err):
    """
    Failure reason for one file. Azure errors add type and status only: their
    message could hold secrets.
    """
    if isinstance(err, AzureError):
        status = getattr(err, "status_code", None)
        return f"upload-error ({type(err).__name__} status={status})"
    return "upload-error"


class Command(BaseCommand):
    help = (
        "Copy existing uploaded files from local disk to Azure Blob Storage. "
        "Safe to re-run before and after switching KIWI_FILE_STORAGE to azure. "
        "Source files are never modified or deleted."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            default=None,
            help="Local uploads root (default: MEDIA_ROOT)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Report what would be copied without writing anything",
        )

    def handle(self, *args, **options):
        config = getattr(settings, "LUMIN8_AZURE_STORAGE", None)
        if config is None:
            raise CommandError(
                "Azure storage is not configured: set the KIWI_AZURE_STORAGE_* variables"
            )

        source = options["source"] or settings.MEDIA_ROOT
        dry_run = options["dry_run"]
        target = AzureBlobStorage(config)

        counts = {"copied": 0, "skipped": 0}
        failed = []
        attachments = Attachment.objects.order_by("id").iterator()
        for processed, attachment in enumerate(attachments, start=1):
            outcome = self.migrate_one(
                target, source, attachment.attachment_file.name, dry_run
            )
            if outcome in counts:
                counts[outcome] += 1
            else:
                failed.append((attachment.pk, attachment.attachment_file.name, outcome))

            if options["verbosity"] >= 1 and processed % PROGRESS_EVERY == 0:
                self.stdout.write(f"processed {processed} attachments")

        self.report(counts, failed, dry_run)

    def report(self, counts, failed, dry_run):
        prefix = "dry-run: " if dry_run else ""
        self.stdout.write(
            f"{prefix}copied={counts['copied']} skipped={counts['skipped']} "
            f"failed={len(failed)}"
        )
        for attachment_id, name, reason in failed:
            self.stdout.write(f"FAILED {attachment_id} {name} {reason}")

        if failed:
            raise CommandError(
                f"{len(failed)} file(s) could not be copied", returncode=1
            )

    @staticmethod
    def migrate_one(target, source, name, dry_run):
        """
        Returns "copied", "skipped" or a failure reason.
        """
        path = os.path.join(source, name)
        try:
            if not os.path.isfile(path):
                # uploaded after the switch, or the local copy was removed
                return "skipped" if target.exists(name) else "missing-source"

            size, md5 = file_digest(path)
            if target.blob_matches(name, size, md5):
                return "skipped"
            if dry_run:
                return "copied"

            target.upload_from_path(name, path, overwrite=True, digest=(size, md5))
            if not target.blob_matches(name, size, md5):
                return "verify-mismatch"
            return "copied"
        except (StorageUnavailable, AzureError, OSError) as err:
            # AzureError: a 4xx the storage layer does not treat as an outage;
            # one bad file must not abort the run before the summary
            return upload_error(err)
