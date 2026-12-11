"""
Django Storage backend for Azure Blob Storage.

Every SDK call goes through ``translate_errors``: connection, authentication,
authorization (401/403) and 5xx errors become ``StorageUnavailable`` (logged
once, without secrets); a missing blob becomes ``FileNotFoundError``.
"""

import hashlib
import logging
import os
from contextlib import contextmanager

from azure.core.exceptions import (
    ClientAuthenticationError,
    HttpResponseError,
    ResourceExistsError,
    ResourceNotFoundError,
    ServiceRequestError,
    ServiceResponseError,
)
from azure.identity import ManagedIdentityCredential, WorkloadIdentityCredential
from azure.storage.blob import BlobServiceClient, ContentSettings, ExponentialRetry
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.utils import timezone
from django.utils.deconstruct import deconstructible
from django.utils.encoding import filepath_to_uri

from lumin8_storage import delete_mode
from lumin8_storage.exceptions import StorageUnavailable

logger = logging.getLogger("lumin8_storage")

CHUNK_SIZE = 1024 * 1024
# The SDK assembles each GET with ``b"".join(list(response))``. The response
# reports its byte count as its length, so ``list()`` briefly reserves 8 bytes of
# pointers per byte downloaded: 8 MiB for a 1 MiB GET. Half a MiB keeps the peak
# per download near 6 MiB (SC-004a: under 10 MB).
GET_SIZE = 512 * 1024
BLOB_CONTENT_TYPE = "application/octet-stream"
# save() picks a free name, then uploads with overwrite=False; a concurrent upload
# can take the name in between (409). Each retry picks a fresh name.
SAVE_ATTEMPTS = 3


def build_container_client(config):
    """
    Return an ``azure.storage.blob.ContainerClient`` for ``config``.
    """
    options = {
        # the SDK default backs off 15 s then 18 s, so an outage would reach the
        # user only after ~35 s; this policy waits about 1 s then 3 s instead
        "retry_policy": ExponentialRetry(
            initial_backoff=1, increment_base=2, retry_total=2, random_jitter_range=1
        ),
        "connection_timeout": config.connect_timeout,
        "read_timeout": config.read_timeout,
        # keep every GET, including the first one, small so that streaming a
        # download never buffers much in memory (see GET_SIZE)
        "max_single_get_size": GET_SIZE,
        "max_chunk_get_size": GET_SIZE,
        "max_single_put_size": 4 * CHUNK_SIZE,
    }

    if config.connection_string:
        service = BlobServiceClient.from_connection_string(
            config.connection_string, **options
        )
        return service.get_container_client(config.container)

    account_url = (
        config.endpoint or f"https://{config.account_name}.blob.core.windows.net"
    )

    if config.auth == "managed_identity":
        credential_options = {}
        if config.managed_identity_client_id:
            credential_options["client_id"] = config.managed_identity_client_id
        if os.environ.get("AZURE_FEDERATED_TOKEN_FILE"):
            # AKS workload identity
            credential = WorkloadIdentityCredential(**credential_options)
        else:
            credential = ManagedIdentityCredential(**credential_options)
        if config.audience:
            options["audience"] = config.audience
    else:
        credential = {
            "account_name": config.account_name,
            "account_key": config.account_key,
        }

    service = BlobServiceClient(account_url, credential=credential, **options)
    return service.get_container_client(config.container)


def _is_unavailable(err):
    """
    Outages and access problems: the user can do nothing about either. 403 covers
    a missing Blob Data role (AuthorizationPermissionMismatch) and a storage
    firewall (AuthorizationFailure); the SDK raises those as plain
    ``HttpResponseError``, not ``ClientAuthenticationError``.
    """
    if isinstance(
        err, (ServiceRequestError, ServiceResponseError, ClientAuthenticationError)
    ):
        return True
    status = getattr(err, "status_code", None)
    return (
        isinstance(err, HttpResponseError)
        and status is not None
        and (status in (401, 403) or status >= 500)
    )


def _log_failure(operation, name, err, config):
    # never log err's message: only its type and status, which cannot hold secrets
    logger.error(
        "Azure storage %s failed for %r (account=%s container=%s): %s status=%s code=%s",
        operation,
        name,
        getattr(config, "account_name", "?"),
        getattr(config, "container", "?"),
        type(err).__name__,
        getattr(err, "status_code", None),
        getattr(err, "error_code", None),
    )


@contextmanager
def translate_errors(operation, name, config=None):
    """
    Map Azure SDK errors to ``StorageUnavailable``; re-raise
    ``ResourceNotFoundError`` and anything else unchanged.
    """
    try:
        yield
    except ResourceNotFoundError:
        raise
    except (HttpResponseError, ServiceRequestError, ServiceResponseError) as err:
        if not _is_unavailable(err):
            raise
        _log_failure(operation, name, err, config)
        raise StorageUnavailable() from err


def chunks_digest(chunks):
    """
    Return (size, md5 digest bytes) of an iterable of byte chunks.
    """
    md5 = hashlib.md5(usedforsecurity=False)  # integrity check only
    size = 0
    for chunk in chunks:
        md5.update(chunk)  # pylint: disable=objects-update-used
        size += len(chunk)
    return size, md5.digest()


def file_digest(path):
    """
    Return (size, md5 digest bytes) of a local file, reading it in chunks.
    """
    with open(path, "rb") as source:
        return chunks_digest(iter(lambda: source.read(CHUNK_SIZE), b""))


def _settings_time(value):
    """Azure times are aware; Django wants naive ones when USE_TZ is off."""
    return value if settings.USE_TZ else timezone.make_naive(value)


def iter_chunks(downloader, name, config):
    """
    Yield the blob in GET_SIZE chunks. Errors after the response has started cannot
    change the status code any more: they are logged and the stream ends early.
    """
    try:
        yield from downloader.chunks()
    except (HttpResponseError, ServiceRequestError, ServiceResponseError) as err:
        _log_failure("stream", name, err, config)


@deconstructible(path="lumin8_storage.storage.AzureBlobStorage")
class AzureBlobStorage(Storage):
    """
    Stores files as blobs named ``<prefix><name>`` in one private container.

    ``url()`` returns ``MEDIA_URL + name``: downloads always go through the
    application (``lumin8_storage.views.ServeUpload``), never directly to Azure.
    """

    def __init__(self, config=None):
        self._config = config
        self._client = None

    @property
    def config(self):
        return self._config or settings.LUMIN8_AZURE_STORAGE

    @property
    def client(self):
        if self._client is None:
            self._client = build_container_client(self.config)
        return self._client

    def blob_name(self, name):
        return self.config.prefix + name

    def _blob(self, name):
        return self.client.get_blob_client(self.blob_name(name))

    def _errors(self, operation, name):
        return translate_errors(operation, self.blob_name(name), self.config)

    # --- Storage API -----------------------------------------------------------

    def _upload(self, name, source, length, md5, overwrite):
        with self._errors("upload", name):
            self._blob(name).upload_blob(
                source,
                length=length,
                overwrite=overwrite,
                content_settings=ContentSettings(
                    content_type=BLOB_CONTENT_TYPE, content_md5=md5
                ),
                max_concurrency=2,
            )

    def save(self, name, content, max_length=None):
        """
        ``Storage.save`` with a retry when another upload took the chosen name
        between ``get_available_name()`` and the upload.
        """
        for _attempt in range(SAVE_ATTEMPTS - 1):
            try:
                return super().save(name, content, max_length=max_length)
            except ResourceExistsError:
                logger.info("Blob name taken by a concurrent upload, retrying")
        return super().save(name, content, max_length=max_length)

    def _save(self, name, content):
        _size, md5 = chunks_digest(content.chunks(CHUNK_SIZE))
        content.seek(0)
        self._upload(name, content, content.size, md5, overwrite=False)
        return name

    def _open(self, name, mode="rb"):  # pylint: disable=unused-argument
        """
        Read the whole blob into memory. Only used by commands and tests;
        downloads are streamed with ``open_stream()``.
        """
        try:
            with self._errors("open", name):
                data = self._blob(name).download_blob().readall()
        except ResourceNotFoundError as err:
            raise FileNotFoundError(name) from err
        return ContentFile(data, name=name)

    def exists(self, name):
        try:
            with self._errors("exists", name):
                return self._blob(name).exists()
        except StorageUnavailable:
            if delete_mode.swallow_unavailable(self.blob_name(name)):
                return False
            raise

    def delete(self, name):
        try:
            with self._errors("delete", name):
                self._blob(name).delete_blob()
        except ResourceNotFoundError:
            return
        except StorageUnavailable:
            if delete_mode.swallow_unavailable(
                self.blob_name(name), untracked_is_leftover=True
            ):
                return
            raise

    def properties(self, name):
        try:
            with self._errors("properties", name):
                return self._blob(name).get_blob_properties()
        except ResourceNotFoundError as err:
            raise FileNotFoundError(name) from err

    def size(self, name):
        return self.properties(name).size

    def get_modified_time(self, name):
        return _settings_time(self.properties(name).last_modified)

    def get_created_time(self, name):
        return _settings_time(self.properties(name).creation_time)

    def get_accessed_time(self, name):
        raise NotImplementedError("Azure Blob Storage does not track access time")

    def path(self, name):
        raise NotImplementedError(
            "Azure blobs have no local path; Attachment.attach_to(update_path=True) "
            "is not supported"
        )

    def listdir(self, path):
        prefix = self.blob_name(path.strip("/") + "/" if path.strip("/") else "")
        directories, files = set(), []
        with self._errors("list", path):
            for blob in self.client.list_blobs(name_starts_with=prefix):
                rest = blob.name[len(prefix) :]
                if "/" in rest:
                    directories.add(rest.split("/", 1)[0])
                else:
                    files.append(rest)
        return sorted(directories), sorted(files)

    def url(self, name):
        return settings.MEDIA_URL + filepath_to_uri(name)

    # --- streaming download ----------------------------------------------------

    def open_stream(self, name):
        """
        Return ``(properties, chunk_iterator)``. Memory use stays at a few
        MiB per download, whatever the file size (see GET_SIZE).
        """
        try:
            with self._errors("download", name):
                downloader = self._blob(name).download_blob(max_concurrency=1)
        except ResourceNotFoundError as err:
            raise FileNotFoundError(name) from err
        return downloader.properties, iter_chunks(
            downloader, self.blob_name(name), self.config
        )

    # --- migration helpers -----------------------------------------------------

    def upload_from_path(self, name, path, overwrite=False, digest=None):
        """
        Stream a local file to the blob ``name`` with its MD5. Pass ``digest``
        (``file_digest(path)``) when already computed to skip a second read.
        """
        size, md5 = digest or file_digest(path)
        with open(path, "rb") as source:
            self._upload(name, source, size, md5, overwrite)

    def blob_matches(self, name, size, md5):
        """
        True when the blob exists with the given size and MD5 digest.
        """
        try:
            properties = self.properties(name)
        except FileNotFoundError:
            return False
        stored_md5 = properties.content_settings.content_md5
        return properties.size == size and bytes(stored_md5 or b"") == md5
