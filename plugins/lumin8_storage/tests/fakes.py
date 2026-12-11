"""
In-memory stand-in for ``azure.storage.blob.ContainerClient`` so that no test
ever opens a network connection.
"""

import base64
import hashlib
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import mock

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from django.contrib.messages.storage import default_storage as message_storage
from django.core.files.storage import default_storage, storages
from django.http import HttpRequest
from django.utils.functional import empty

CHUNK = 1024 * 1024


def _read_all(data):
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    if isinstance(data, str):
        return data.encode()
    if hasattr(data, "read"):
        return data.read()
    return b"".join(data)


class FakeDownloader:
    def __init__(self, properties, data):
        self.properties = properties
        self.data = data

    def chunks(self):
        for start in range(0, len(self.data), CHUNK):
            yield self.data[start : start + CHUNK]

    def readall(self):
        return self.data


class FakeBlobClient:
    def __init__(self, container, name):
        self.container = container
        self.name = name

    def _stored(self):
        try:
            return self.container.blobs[self.name]
        except KeyError as err:
            raise ResourceNotFoundError("The specified blob does not exist.") from err

    def upload_blob(self, data, overwrite=False, content_settings=None, **kwargs):
        self.container.check("upload", self.name)
        if self.name in self.container.blobs and not overwrite:
            raise ResourceExistsError("The specified blob already exists.")
        self.container.put(self.name, _read_all(data), content_settings)
        self.container.upload_kwargs.append(kwargs)

    def exists(self, **_kwargs):
        self.container.check("exists", self.name)
        return self.name in self.container.blobs

    def get_blob_properties(self, **_kwargs):
        self.container.check("properties", self.name)
        return self._stored()["properties"]

    def download_blob(self, **_kwargs):
        self.container.check("download", self.name)
        stored = self._stored()
        return FakeDownloader(stored["properties"], stored["data"])

    def delete_blob(self, **_kwargs):
        self.container.check("delete", self.name)
        self._stored()
        del self.container.blobs[self.name]


class FakeContainerClient:  # pylint: disable=too-many-instance-attributes
    def __init__(self, name="kiwi-test"):
        self.container_name = name
        self.blobs = {}
        self.calls = []
        self.upload_kwargs = []
        self.public_access = None
        self.failure = None
        self.failing_ops = None
        self.counter = 0

    # --- test controls -----------------------------------------------------------

    def fail_with(self, exc, ops=None):
        """
        Make every call (or only the operations in ``ops``) raise ``exc``.
        Operations: upload, exists, properties, download, delete, container, list.
        """
        self.failure = exc
        self.failing_ops = set(ops) if ops else None

    def set_public(self, public):
        self.public_access = "blob" if public else None

    def check(self, op, name=None):
        self.calls.append((op, name))
        if self.failure is not None and (
            self.failing_ops is None or op in self.failing_ops
        ):
            raise self.failure

    def put(self, name, data, content_settings=None):
        self.counter += 1
        content_settings = content_settings or SimpleNamespace(
            content_type="application/octet-stream", content_md5=None
        )
        self.blobs[name] = {
            "data": data,
            "properties": SimpleNamespace(
                name=name,
                size=len(data),
                etag=f'"0x{self.counter:016X}"',
                last_modified=datetime(
                    2026, 12, 11, 10, 0, self.counter % 60, tzinfo=UTC
                ),
                content_settings=content_settings,
            ),
        }

    def put_with_md5(self, name, data):
        """
        Store a blob as the storage backend would, with its MD5 set.
        """
        self.put(
            name,
            data,
            SimpleNamespace(
                content_type="application/octet-stream",
                content_md5=bytearray(hashlib.md5(data).digest()),  # nosec:B324
            ),
        )

    # --- ContainerClient subset ----------------------------------------------------

    def get_blob_client(self, name):
        return FakeBlobClient(self, name)

    def get_container_properties(self, **_kwargs):
        self.check("container")
        return SimpleNamespace(
            name=self.container_name, public_access=self.public_access
        )

    def list_blobs(self, name_starts_with=None, **_kwargs):
        self.check("list")
        names = sorted(self.blobs)
        if name_starts_with:
            names = filter(lambda name: name.startswith(name_starts_with), names)
        return list(map(lambda name: self.blobs[name]["properties"], names))

    def upload_blob(self, name, data, overwrite=False, **kwargs):
        return self.get_blob_client(name).upload_blob(
            data, overwrite=overwrite, **kwargs
        )

    def download_blob(self, name, **kwargs):
        return self.get_blob_client(name).download_blob(**kwargs)

    def delete_blob(self, name, **kwargs):
        return self.get_blob_client(name).delete_blob(**kwargs)


def reset_default_storage():
    """
    Forget the cached default storage instance (and with it its Azure client).
    """
    storages._storages.pop("default", None)  # pylint: disable=protected-access
    default_storage._wrapped = empty  # pylint: disable=protected-access


class FakeAzureMixin:
    # pylint: disable=invalid-name
    """
    For ``django.test.TestCase`` subclasses: every Azure client is a fresh
    ``FakeContainerClient`` available as ``self.container``.
    """

    def setUp(self):
        super().setUp()
        self.container = FakeContainerClient()
        self.client_patcher = mock.patch(
            "lumin8_storage.storage.build_container_client",
            return_value=self.container,
        )
        self.build_client = self.client_patcher.start()
        reset_default_storage()

    def tearDown(self):
        self.client_patcher.stop()
        reset_default_storage()
        super().tearDown()


def b64(data):
    return base64.b64encode(data).decode()


def shown_messages(client):
    """
    Messages persisted for the next page, read from the client's cookies and
    session the same way MessageMiddleware does.
    """
    request = HttpRequest()
    request.COOKIES = {key: morsel.value for key, morsel in client.cookies.items()}
    request.session = client.session
    return list(map(str, message_storage(request)))
